"""Phase 3 Kurdish text: orthography layer, language gating, word list, ambiguity, verification checks."""

from __future__ import annotations

import gzip
import io
import json
import tarfile

import pytest

from kurdpdf import KurdPDF
from kurdpdf.cli import main
from kurdpdf.layout.order import order_page
from kurdpdf.metrics import cer
from kurdpdf.text.ambiguity import settle
from kurdpdf.text.lexicon import Lexicon, import_lexicon, load_lexicon
from kurdpdf.text.orthography import RULES, Orthography, heh_spellings, parse_rules, same_reading, sorani_rank

from .conftest import SORANI_SAMPLE
from .test_resolution import _shaped, ref_atlas, visual  # noqa: F401  (ref_atlas is a fixture)

ZWNJ = "‌"
CKB = "ئەم کتێبە لە ساڵی 2024 نووسراوە"


def ortho(text, rules=None):
    return Orthography(parse_rules(rules)).page(text)[0]


# -- orthography wrapper (FR-52, FR-53, FR-04) ----------------------------------------------


def test_orthography_applies_zimankit_rules():
    assert ortho("كوردستان و رووبار و ئەم كتێبە چییە?") == "کوردستان و ڕووبار و ئەم کتێبە چییە؟"
    assert ortho("ده‌ڕوات بۆ ماڵه‌وه لەگەڵ هاوڕێکانی").startswith("دەڕوات بۆ ماڵەو")  # HEH+ZWNJ is AE


def test_orthography_never_removes_text():
    line = f"{CKB} سەردانی https://example.org/a?b=1 بکە یان a@b.com 😀 بنووسە"
    out = ortho(line)
    for kept in ("2024", "https://example.org/a?b=1", "a@b.com", "😀"):
        assert kept in out
    assert ortho("ساڵی ٢٠٢٤ لە کوردستان بوو") == "ساڵی ٢٠٢٤ لە کوردستان بوو"  # digits as written


def test_harakat_tatweel_and_zwnj_kept_by_default():
    text = "مُحَمَّد لە کـــوردستان دەژی و دەیەوێت بڕوات"
    assert ortho(text) == text
    assert ortho("ئەو کتێبی نوێ‌ی کڕی لە بازاڕ") == "ئەو کتێبی نوێ‌ی کڕی لە بازاڕ"


def test_rules_can_be_turned_off_one_by_one():
    text = "رووبار و ئێمە مُحَمَّد کـــورد دەبینین?"
    assert ortho(text, "+strip-harakat,+strip-tatweel") == "ڕووبار و ئێمە محمد کورد دەبینین؟"
    assert ortho(text, "-initial-r").startswith("رووبار")
    assert ortho(text, "-punctuation").endswith("?")
    assert ortho("ئەم پیاوە ئاو دەخوات و اسپ", "-initial-hamza").endswith(" اسپ")
    with pytest.raises(ValueError, match="unknown orthography rule"):
        parse_rules("-nope")
    assert set(parse_rules(None)) == set(RULES)


def test_rules_run_only_on_kurdish_lines():
    english = "This line is English, isn't it? Yes."
    text, langs = Orthography().page(f"{CKB}\n{english}\nرووبار")
    lines = text.split("\n")
    assert lines[1] == english  # Latin punctuation untouched
    assert lines[2] == "ڕووبار"  # a short line takes the page language
    assert langs["ckb"] == 2


def test_arabic_word_ligature_signs_stay_as_written():
    # zimankit spells ﷺ out as صلی ئالله علیه وسلم; 005 draws it from Ali- Arabesque after پێغەمبەر
    text, langs = Orthography().page("هات بـۆ لای پێغەمبـەر ﷺ و موسـڵمان بـوو")
    assert langs == {"ckb": 1} and "پێغەمبـەر ﷺ و" in text
    assert Orthography().page("ڕۆژی هەینی بسم ﷲ")[0].endswith("ﷲ")


def test_word_final_hamza_stays_and_the_rule_can_be_turned_off():
    # zimankit writes every ء as ئ; Arabic names end with ء (ضیاء الدین), no Sorani word with ئ
    line = "فەرهەنگەکەی یوسف ضیاء الدین و شیءُ و (سماء)دا و جزءی کتێبەکە"
    text = ortho(line)
    assert "ضیاء الدین" in text and "شیءُ" in text and "(سماء)دا" in text
    assert "جزئی" in text  # an inner ء still reads ئ
    assert "ضیائ" in ortho(line, "-final-hamza")


def test_persian_lines_keep_heh_and_zwnj_and_take_persian_letters():
    # KURDISH.pdf, a Persian book: نوشته‌ي reads Sorani only after the letter mapping (ەی)
    page = "نوشته‌ي: پروفسور ژويس بلو- ويسي باراك\nاستادان زبان و ادبيات كُردي- دانشگاه سور بن پاريس\n"
    page += "اين كتاب در اصل براي دانشجويان رشته زبان و ادبيات كردي نوشته شده است"
    text, langs = Orthography().page(page)
    assert text.split("\n")[0] == "نوشته‌ی: پروفسور ژویس بلو- ویسی باراک"
    assert "ادبیات کُردی" in text and "ckb" not in langs
    assert Orthography().page(page + "\nترجمه\u200cي: علي بلخكانلو")[0].endswith("ترجمه\u200cی: علی بلخکانلو")
    kept, _ = Orthography(parse_rules("-persian-letters")).page(page)
    assert kept.split("\n")[0] == page.split("\n")[0]
    # on a legacy-encoded Kurdish page the same spelling is Kurdish
    legacy = "ئهم كتێبه لهسهر زمانی كوردی نووسراوه و زۆر باشه\nنوشته‌ي: پروفسور ژويس بلو- ويسي باراك"
    assert Orthography().page(legacy)[0].split("\n")[1].startswith("نوشتەی")


def test_brackets_turn_round_in_right_to_left_lines_only_when_asked():
    from kurdpdf.text.brackets import swap_brackets

    page = "پاشکۆی فەرهەنگەکەی )یوسف پاشای خالدی( و )نەو بەهار(دا\nsee (page 4) [here]\n(١٨٩٣) ساڵی [کورد]"
    assert ortho(page).startswith("پاشکۆی فەرهەنگەکەی )یوسف")  # kept as written by default
    swapped = ortho(page, "+swap-brackets").split("\n")
    assert "(یوسف پاشای خالدی)" in swapped[0] and "(نەو بەهار)دا" in swapped[0]
    assert swapped[1] == "see (page 4) [here]"  # a left-to-right line keeps its brackets
    assert swap_brackets("(١٨٩٣) ساڵی [کورد]") == ")١٨٩٣( ساڵی ]کورد["  # the first letter decides
    assert swap_brackets("") == "" and swap_brackets("١٢ (٣)") == "١٢ (٣)"  # no letter: kept
    assert swap_brackets("» دنیاي ایراني« و ›کورد‹") == "« دنیاي ایراني» و ‹کورد›"  # guillemets too
    assert swap_brackets("«quoted»") == "«quoted»"


def test_legacy_spelling_is_identified_as_kurdish():
    # HEH+ZWNJ, Arabic KAF and YEH make raw text look Persian; identification runs on normalized text
    text, langs = Orthography().page("ئه‌م كتێبه‌ له‌ ساڵی ٢٠٠٥ نووسراوه‌ و زۆر باشه‌")
    assert langs == {"ckb": 1} and text.startswith("ئەم کتێبە لە")


LEGACY = "ئهوه دهقی ئیمهیلهکهی منه بۆ نووسهر\nتهنیا ئهو خهڵکه سهیر دهکهن و هاوڕێکانی شاهید دهبینن"
WORDS = Lexicon(
    {"ئەوە": 90, "دەقی": 9, "ئیمەیل": 3, "نووسەر": 5, "تەنیا": 9, "ئەو": 99, "سەیر": 4, "دەکەن": 20, "شاهید": 2}
)


def test_legacy_heh_inside_words_is_read_with_the_word_list():
    text, _ = Orthography().page(LEGACY, WORDS)
    assert text.split("\n")[0] == "ئەوە دەقی ئیمەیلەکەی منە بۆ نووسەر"  # ئیمەیلەکەی: stem ئیمەیل
    # خهڵکە and دهبینن: no listed spelling, kept as written; شاهید is listed with its ه
    assert text.split("\n")[1] == "تەنیا ئەو خهڵکە سەیر دەکەن و هاوڕێکانی شاهید دهبینن"


def test_legacy_heh_inside_words_can_be_turned_off_and_needs_a_legacy_page():
    off, _ = Orthography(parse_rules("-legacy-heh-medial")).page(LEGACY, WORDS)
    assert off.startswith("ئهوە دهقی") and "نووسهر" in off  # only zimankit's word-final rule
    modern = "ئەوە دەقی ئیمەیلەکەی منە بۆ نووسەر و شاهید و ڕێگاکانی تر و دهقی"
    assert Orthography().page(modern, WORDS)[0] == modern  # not legacy encoded: nothing to settle
    loads = []
    Orthography().page("ئەم کتێبە زۆر باشە و نوێیە", lambda: loads.append(1) or WORDS)
    assert not loads  # no ه after a first letter: the word list is not loaded


def test_a_few_ae_letters_do_not_hide_a_legacy_page():
    # zimankit's detection gives up at the first ە; one heading set later must not stop the page
    text, _ = Orthography().page("دەستپێک\n" + LEGACY + "\nکهوته ناو دهریاکه و ڕۆیشته ماڵهکه", WORDS)
    assert "ئەوە دەقی" in text and "کهوتە" in text


def test_word_list_finds_legacy_text_that_writes_ae_after_letters_that_do_not_join():
    # ە after د ر و ژ, ه after letters that join: too many ە for the letter-count check
    text = "دەسهڵاتدارەکه ئهوه دهقی نووسهر وەک ڕۆژەکه سەیر دهکهن\nئەو تهنیا ڕەنگ دەدات"
    out, _ = Orthography().page(text, WORDS)
    assert "ئەوە دەقی نووسەر" in out and "دەکەن" in out and "تەنیا" in out
    listed = Lexicon({w: 5 for w in ("دهقی", "ئهوه", "دهکهن", "ئەو")})  # the ه spellings are words here
    assert Orthography().page(text, listed)[0] == Orthography(parse_rules("-legacy-heh-medial")).page(text)[0]


def test_legacy_kurdish_lines_on_a_foreign_page_are_fixed():
    english = "This line is English, isn't it? Yes.\n" * 3
    text, langs = Orthography().page(english + "ئهوه دهقی ئیمهیلهکهی منه بۆ نووسهر به زمانی ئاڵمانی:", WORDS)
    assert langs == {"eng": 3, "ckb": 1} and text.endswith("ئەوە دەقی ئیمەیلەکەی منە بۆ نووسەر بە زمانی ئاڵمانی:")


STANDINS = "ئةطةر بؤ نويَذ دةضيت ثيَش ئةوةى رِيَطاكة بطريت\nقال الله تعالى: ذلك الكتاب لا ريب فيه\nكيَ ئةم ذيانة دةبينيَت"
STANDIN_WORDS = Lexicon(
    {w: 5 for w in ("ئەگەر", "بۆ", "نوێژ", "دەچیت", "پێش", "ئەوەی", "ڕێگاکە", "بگریت", "کێ", "کی", "ژیانە", "ئەم")}
)


def test_arabic_keyboard_stand_ins_are_read_as_kurdish_letters():
    text, langs = Orthography().page(STANDINS, STANDIN_WORDS)
    lines = text.split("\n")
    assert lines[0] == "ئەگەر بۆ نوێژ دەچیت پێش ئەوەی ڕێگاکە بگریت"
    assert lines[2].startswith("کێ ئەم ژیانە")  # کیَ: known both ways without marks, the v reading wins
    assert "ذلك الكتاب" in lines[1] and "الله" in lines[1]  # quoted Arabic keeps its letters and ال
    assert langs.get("ckb", 0) >= 2


def test_arabic_keyboard_stand_ins_need_a_page_typed_that_way_and_can_be_turned_off():
    arabic = "قال الله تعالى: ذلك الكتاب لا ريب فيه هدى للمتقين الذين يؤمنون بالغيب"
    assert Orthography().page(arabic, STANDIN_WORDS)[0] == arabic  # Arabic: no inner ة, no Kurdish word
    off, _ = Orthography(parse_rules("-legacy-arabic-letters")).page(STANDINS, STANDIN_WORDS)
    assert off.split("\n")[0] == STANDINS.split("\n")[0]  # read as Arabic, left as written
    # without a word list, words with an inner ة (never Arabic) are still read
    text, _ = Orthography().page("ئةطةر دةضيت بؤ ثيَشةوة دةرطاكة", None)
    assert text.startswith("ئەگەر دەچیت") and text.endswith("پێشەوە دەرگاکە")


def test_short_words_and_marks_alone_do_not_show_a_stand_in_page():
    # a chain of narrators: ثى and ثن are too short to tell, يَد changes only a mark Arabic writes
    words = Lexicon({w: 5 for w in ("پی", "پن", "ێد", "قاڵ")})
    arabic = "حَدَّثَنَا عَبْد الرَّزَّاق قَالَ ثى ثي ثن يَد"
    assert Orthography().page(arabic, words)[0] == arabic
    # a short word with a stand-in letter and the v mark does show it: ذيَ is ژێ
    words = Lexicon({w: 5 for w in ("ژێ", "ژەی", "ئاژێ")})
    assert Orthography().page("ذيَ و ذيَ ذةى ئاذيَ", words)[0] == "ژێ و ژێ ژەی ئاژێ"
    assert Orthography().page("ذێ و ذێ ذەی ئاذێ", words)[0] == "ژێ و ژێ ژەی ئاژێ"  # ێ already composed


def test_words_with_sorani_letters_read_their_stand_ins_on_any_page():
    # one footer word typed on an Arabic keyboard on a Unicode Kurdish page: too few to show the page
    words = Lexicon({w: 5 for w in ("ئەم", "کتێبە", "مافی", "چاپ", "پارێزراوە")})
    page = "ئەم کتێبە حەدیث و قَالَ\nمافی چاپ پاریَزراوە"
    text, _ = Orthography().page(page, words)
    assert text.endswith("پارێزراوە")
    assert "حەدیث" in text and "قَالَ" in text  # unknown in Kurdish spelling, or no Sorani letter


def test_arabic_article_words_keep_their_bare_alef():
    text, _ = Orthography().page("قورئان دەڵێت: قال الله تعالى و الحمد لله و ئەم کتێبە اسپ", None)
    assert "الله" in text and "الحمد" in text and "ئالله" not in text
    assert text.endswith("ئاسپ")  # other bare alefs still get the hamza


def test_suffixes_joined_to_brackets_quotes_and_hyphens_take_no_hamza():
    o = Orthography()
    assert o.line("لە (ڕوانگە)ەوە") == "لە (ڕوانگە)ەوە"  # was (ڕوانگە)ئەوە
    assert o.line('«کورد»ەکان "تەمبەڵ"انەش') == '«کورد»ەکان "تەمبەڵ"انەش'
    assert o.line("مۆرفیمی /-ەکە/ەوە و (ێ)") == "مۆرفیمی /-ەکە/ەوە و (ێ)"  # cited suffixes
    assert o.line("(اسمان) ەوە کوردی-ئینگلیزی") == "(ئاسمان) ئەوە کوردی-ئینگلیزی"  # words still take it
    assert Orthography(parse_rules("-attached-suffix")).line("(ڕوانگە)ەوە") == "(ڕوانگە)ئەوە"


def test_marks_and_kashida_stay_on_their_letter_when_the_next_letter_changes():
    o = Orthography()
    assert o.line("رَحْمَةُ") == "ڕَحْمَەُ"  # the fatha of م stays on م when ة becomes ە (was مەَُ)
    assert o.line("سَعِيدُ") == "سَعِیدُ"  # the kasra of ع stays before ی
    legacy = o.page("ئــهو کتێبه زۆر باشه بۆ ئێمه", Lexicon(words={"ئەو": 9}))[0]
    assert legacy.startswith("ئــەو کتێبە")  # legacy ه to ە: the kashida stays after ئ (was ئەــو)
    assert o.line("بکـات\u200cو") == "بکـات و"


def test_legacy_heh_after_a_kashida_is_read_as_ae():
    o = Orthography()
    # کارامازۆف stretches words with kashida: zimankit read the letters around it as apart (بــه stayed)
    line = o.line("بــه یــه بـه‌ ئــهوه کتێبه", o._options(True))
    assert line == "بــە یــە بـە ئــهوە کتێبە"
    assert o.line("بــه", o._options(False)) == "بــه"  # not legacy encoded: ه stays
    assert o.line("(٨)ـەمین ـێ") == "(٨)ـەمین ـێ"  # a kashida after no letter is not inner
    assert Orthography(parse_rules("strip-tatweel")).line("بــه", o._options(True)) == "بە"
    # legacy ه inside a stretched word: the word list is asked without the kashida, which stays
    words = Lexicon({"ئەوە": 90, "دەقی": 9, "ئیمەیل": 3, "نووسەر": 5, "تەنیا": 9, "ئەو": 99, "سەیر": 4, "دەکەن": 20})
    page = "ئهوه دهقی ئیمهیلهکهی منه بۆ نووسهر\nتهنیا ئهو خهڵکه سـهیر دهکـهن و هاوڕێکانی شاهید دهبینن"
    assert "تەنیا ئەو خهڵکە سـەیر دەکـەن" in o.page(page, words)[0]


def test_suffix_after_a_kashida_takes_no_hamza():
    o = Orthography()
    assert o.line("(٨)ـەمین ـێ") == "(٨)ـەمین ـێ"  # was (٨)ئـەمین ئـێ
    assert o.line("سـ ـێ\u200cو") == "سـ ـێ و"  # the ZWNJ after the suffix still reads as a space
    assert o.line("کتێبـەکان") == "کتێبـەکان"


def test_arabic_words_the_word_list_does_not_know_keep_their_alef():
    words = Lexicon(words={"ئەوە": 9, "ئەو": 9, "ئاسمان": 9, "کتێب": 9, "دەڵێت": 9})
    line = "ئەوە کتێبە دەڵێت ابن احمد أُمَّةِ اسمان ەوە ارێزێت"
    text, _ = Orthography().page(line, words)
    out = text.split()
    assert out[3:5] == ["ابن", "احمد"] and out[5].startswith("أُم")  # not ئابن ئاحمد ئەُم
    assert out[6:] == ["ئاسمان", "ئەوە", "ئارێزێت"]  # known words and words with Kurdish letters
    # a page that writes ئ itself reads أ إ آ as Arabic, even where the word list knows the Kurdish spelling
    assert "أو" in Orthography().page("ئەوە ئەو ئاسمان أو إبن", words)[0]
    assert "ئەو" in Orthography().page("أو کتێب", words)[0].split()  # no ئ on the page: ئەو typed with أ
    assert "ئابن" in Orthography().page(line, None)[0]  # without a word list nothing is kept
    assert "ئابن" in Orthography(parse_rules("-arabic-initial")).page(line, words)[0]


def test_arabic_article_and_hamza_seat_words_keep_their_letters():
    o = Orthography()
    # 004: an Arabic running head and title the page language made Kurdish (العمومیە, الئِسْلَامِیەُ)
    assert o.page("کشف تلبیس العمومیة")[0] == "کشف تلبیس العمومیة"
    assert o.page("الدوْلَةُ الإِسْلَامِيةُ")[0] == "الدوْلَةُ الإِسْلَامِیةُ"  # ي ك take the Sorani shape
    assert o.line("القران الكريم") == "القران الکریم"
    line = o.line("لە شرح أهل السنة والجماعة، حلية الأولياء فإذا نعيم (السنة,)")
    assert "السنة والجماعة،" in line and "الأولیاء فإذا" in line  # not السنە والجماعە، الئولیائ فئیذا
    assert line.endswith("(السنة،)")  # the punctuation around an Arabic word still follows the rules
    assert "حلیە" in line  # no article or inner seat: read as Kurdish
    # words with a letter Arabic does not write, the Arabic keyboard's ؤ, and Kurdish words are read as before
    off = Orthography(parse_rules("-arabic-words"))
    # legacy Kurdish: لأ for ڵا (بەڵام, بڵاو) and باڵ, کاڵا written without their v are no Arabic words
    legacy = "بهلأم بلأوكراوه دهسهلآأته بالهكانه كالاكه لله"
    assert o.line(legacy, o._options(True)) == off.line(legacy, off._options(True))
    kurdish = "الشاهنامە‌ی بؤية کتێبة"
    assert o.line(kurdish) == off.line(kurdish) and o.line("کتێبة") == "کتێبە"
    assert Orthography(parse_rules("strip-harakat")).line("الدوْلَةُ") == "الدولة"
    assert off.line("الدوْلَةُ") == "الدوْلَەُ"
    # kurdistan p. 10: a Kurdish suffix after the closing bracket keeps the Arabic word before it
    assert "الأولین(ە،" in o.line("هەموو )أســاطیــر الأولین(ە، واتە")
    words = Lexicon(words={"هەموو": 9, "واتە": 9, "ئەفسانە": 9})
    line = "شتانەی تۆ باسی دەکەیت هەموو )أســاطیــر الأولین(ە، واتە ئەفسانەی"
    assert ")أســاطیــر الأولین(ە،" in o.page(line, words)[0]  # kashidas kept, no ئ
    assert o.line("(القرآن الكريم)ەوە") == "(القرآن الکریم)ەوە"
    assert off.line("الأولین)ە") == "الئولین)ە"


# -- word list ----------------------------------------------------------------------------------


def test_lexicon_import_formats_and_notice(tmp_path):
    src = tmp_path / "words.csv"
    src.write_text("word,frequency\nكوردستان,10\nکوردستان,5\nلە,100\n", encoding="utf-8")
    (tmp_path / "NOTICE").write_text("CC BY-SA 4.0", encoding="utf-8")
    dest, count = import_lexicon(src, tmp_path / "out" / "lexicon-ckb.tsv.gz")
    assert count == 2  # the Arabic-KAF spelling is merged into the Sorani one
    lex = load_lexicon(dest)
    assert lex.frequency("کوردستان") == 15 and lex.frequency("كوردستان") == 15 and "ڵە" not in lex
    assert (dest.parent / "lexicon-ckb.NOTICE").read_text(encoding="utf-8") == "CC BY-SA 4.0"


def test_lexicon_bundle_import(tmp_path):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    table = pa.table(
        {"word": ["لە", "کە", "خراپ"], "frequency": [9, 7, 3], "quality_tier": ["gold", "silver", "bronze"]}
    )
    buf = io.BytesIO()
    pq.write_table(table, buf)
    from compression import zstd

    bundle = tmp_path / "lex.tar.zst"
    with zstd.open(bundle, "wb") as raw, tarfile.open(fileobj=raw, mode="w|") as tar:
        kmr = io.BytesIO()
        pq.write_table(pa.table({"word": ["Welatê", "zimanê"], "frequency": [4, 2]}), kmr)
        members = (
            ("lex/kurdish_words_ckb.parquet", buf.getvalue()),
            ("lex/kurdish_words_kmr.parquet", kmr.getvalue()),
            ("lex/NOTICE", b"notice"),
        )
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    dest, count = import_lexicon(bundle, tmp_path / "l.tsv.gz")
    assert count == 2 and "خراپ" not in load_lexicon(dest)  # the bronze tier is left out
    dest, count = import_lexicon(bundle, tmp_path / "k.tsv.gz", "kmr")
    kmr_list = load_lexicon(dest, "kmr")
    assert count == 2 and kmr_list.lang == "kmr" and "welatê" in kmr_list and "WELATÊ" in kmr_list


def test_lexicon_command_imports_both_tables_of_a_bundle(tmp_path, monkeypatch):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    from compression import zstd

    from kurdpdf.cli import main

    bundle = tmp_path / "lex.tar.zst"
    with zstd.open(bundle, "wb") as raw, tarfile.open(fileobj=raw, mode="w|") as tar:
        for name, words in (("kurdish_words_ckb.parquet", ["لە", "کە"]), ("kurdish_words_kmr.parquet", ["li", "ji"])):
            buf = io.BytesIO()
            pq.write_table(pa.table({"word": words}), buf)
            info = tarfile.TarInfo(name)
            info.size = len(buf.getvalue())
            tar.addfile(info, io.BytesIO(buf.getvalue()))
    assert main(["lexicon", "import", str(bundle), "--output", str(tmp_path / "lexicon-ckb.tsv.gz")]) == 0
    assert "ji" in load_lexicon(tmp_path / "lexicon-kmr.tsv.gz", "kmr")
    plain = tmp_path / "peyv.txt"
    plain.write_text("Kurdî\nZiman\n", encoding="utf-8")
    assert main(["lexicon", "import", str(plain), "--lang", "kmr", "--output", str(tmp_path / "p.tsv.gz")]) == 0
    assert "kurdî" in load_lexicon(tmp_path / "p.tsv.gz", "kmr")


def test_fallback_word_list():
    lex = load_lexicon()  # the test environment has no imported list
    assert lex.source == "fallback" and "لە" in lex and "کوردستان" in lex
    kmr = load_lexicon(None, "kmr")  # zimankit's Kurmanji function words
    assert kmr.source == "fallback" and kmr.lang == "kmr" and "ez" in kmr


def _word_glyphs(drawn: str, index: int, chars: str, alternatives: tuple[str, ...]):
    glyphs = visual(drawn)
    glyphs[index].chars, glyphs[index].alternatives = chars, alternatives
    return glyphs


def test_word_list_settles_ambiguity_class():
    # "ماڵەوە" drawn right to left; its last letter is a HEH/AE glyph left on HEH
    glyphs = _word_glyphs("ەوەڵام", 0, "ه", ("ه", "ە"))
    lines = order_page(glyphs)
    assert lines[0].text == "ماڵەوه"
    result = settle(lines, Lexicon({"ماڵەوە": 10}))
    assert (result.glyphs, result.undecided) == (1, 0)
    assert lines[0].text == "ماڵەوە" and glyphs[0].source == "wordlist" and not glyphs[0].alternatives


def test_word_list_prefers_frequent_word_and_keeps_default_when_unknown():
    glyphs = _word_glyphs("ەوەڵام", 0, "ه", ("ه", "ە"))
    lines = order_page(glyphs)
    settle(lines, Lexicon({"ماڵەوە": 2, "ماڵەوه": 50}))
    assert lines[0].text == "ماڵەوه"  # the more frequent known spelling wins
    glyphs = _word_glyphs("ەوەڵام", 0, "ه", ("ه", "ە"))
    lines = order_page(glyphs)
    result = settle(lines, Lexicon({"کورد": 1}))
    assert result.undecided == 1 and lines[0].text == "ماڵەوه" and glyphs[0].source == "atlas"


def test_classes_of_one_spelling_keep_the_default_without_a_warning():
    # unknown words whose only class is ک/ك or ٢/۲ read the same either way: nothing is undecided
    for drawn, i, chars, alts in (("دروك", 3, "ک", ("ک", "ك")), ("٢٠٢٤", 0, "٢", ("٢", "۲"))):
        glyphs = _word_glyphs(drawn, i, chars, alts)
        lines = order_page(glyphs)
        result = settle(lines, Lexicon({"ماڵ": 1}))
        assert result.undecided == 0 and glyphs[i].chars == chars and glyphs[i].alternatives == alts
    assert not same_reading(("ه", "ە"))


# -- extraction: the C3 fixture and the three layers (FR-03) -------------------------------------


def test_c3_fixture_text_layer(tmp_path, sorani_font, ref_atlas):  # noqa: F811
    doc = KurdPDF(_shaped(tmp_path / "s.pdf", sorani_font, SORANI_SAMPLE), atlas=ref_atlas).extract()
    page = doc.pages[0]
    assert page.text is not None and cer(page.text, SORANI_SAMPLE) == 0.0
    assert page.languages == {"ckb": 1} and doc.tools["zimankit"]
    assert page.best_text() == page.text
    off = KurdPDF(tmp_path / "s.pdf", atlas=ref_atlas, orthography=False).extract().pages[0]
    assert off.text is None and off.best_text() == off.resolved


def test_json_has_three_layers_and_versions(tmp_path, sorani_font, ref_atlas):  # noqa: F811
    pdf = _shaped(tmp_path / "s.pdf", sorani_font, SORANI_SAMPLE)
    atlas = str(ref_atlas)
    assert main(["--raw", str(pdf), "--format", "json", "--out", str(tmp_path / "o"), "--atlas", atlas]) == 0
    data = json.loads((tmp_path / "o" / "s.json").read_text(encoding="utf-8"))
    page = data["document"]["pages"][0]
    assert {"raw", "resolved", "text", "languages"} <= set(page)
    assert "zimankit" in data["document"]["tools"]


# -- verification checks (FR-51) ------------------------------------------------------------------


def test_low_verification_warns_and_strict_fails(tmp_path, sorani_font, ref_atlas, monkeypatch):  # noqa: F811
    pdf = _shaped(tmp_path / "s.pdf", sorani_font, SORANI_SAMPLE)
    monkeypatch.setattr("kurdpdf.extract.Verifier.line", lambda self, line: (1, 10))
    page = KurdPDF(pdf, atlas=ref_atlas).extract().pages[0]
    assert page.verification == 0.1 and any(w.code == "low-verification" for w in page.warnings)
    args = ["--raw", str(pdf), "--out", str(tmp_path / "o"), "--atlas", str(ref_atlas)]
    assert main(args) == 0  # a warning only
    assert main([*args, "--overwrite", "--strict"]) == 6
    assert (tmp_path / "o" / "s.txt").exists()  # the files are still written
    assert main([*args, "--overwrite", "--strict", "--min-verification", "0.05"]) == 0


def test_cli_rule_and_lexicon_errors(tmp_path, latin_pdf, monkeypatch):
    assert main(["--raw", str(latin_pdf), "--out", str(tmp_path), "--rules=-nope"]) == 3
    assert main(["--raw", str(latin_pdf), "--out", str(tmp_path), "--lexicon", str(tmp_path / "x")]) == 3
    assert main(["--raw", str(latin_pdf), "--out", str(tmp_path), "--min-verification", "2"]) == 3
    cfg = tmp_path / "c.toml"
    cfg.write_text('[orthography]\nrules = ["-nope"]\n', encoding="utf-8")
    monkeypatch.setenv("KURDPDF_CONFIG", str(cfg))
    assert main(["--raw", "inspect", str(latin_pdf)]) == 4


def test_cli_lexicon_import_and_list(tmp_path, capsys, monkeypatch):
    target = tmp_path / "lex.tsv.gz"
    monkeypatch.setenv("KURDPDF_LEXICON", str(target))
    src = tmp_path / "w.txt"
    src.write_text("کوردستان\t3\nزمان\n", encoding="utf-8")
    assert main(["--raw", "lexicon", "import", str(src)]) == 0
    assert "2 words" in capsys.readouterr().out
    with gzip.open(target, "rt", encoding="utf-8") as fh:
        assert fh.readline() == "کوردستان\t3\n"
    assert main(["--raw", "lexicon", "list"]) == 0
    assert str(target) in capsys.readouterr().out
    assert main(["--raw", "lexicon", "import", str(tmp_path / "missing.txt")]) == 3


def test_legacy_words_with_too_many_inner_heh_stay_as_written():
    # past MAX_HEH inner ه there are no spellings to try
    long = "ل" + "ه" * 7 + "ن"
    text, _ = Orthography().page(LEGACY + " " + long, WORDS)
    assert text.startswith("ئەوە دەقی") and long in text


def test_small_v_composed_into_its_letter_is_not_put_back():
    # zimankit reads ل + U+065A as ڵ; the v is in the letter now, other marks stay
    text, _ = Orthography().page("دەولٚەتی خەلٚکی وٚ کوٚڕ بەلَٚێ بلاٚوکرێتەوە")
    # ئ before a word-initial vowel; the v of a لا ligature comes after its alef
    assert text == "دەوڵەتی خەڵکی ئۆ کۆڕ بەلَٚێ بڵاوکرێتەوە"


def test_heh_spellings_skip_double_ae():
    # word lists carry runs like ئەەەەن from stretched text; they must not confirm a reading
    assert heh_spellings("خهڵکه") == ["خەڵکە", "خەڵکه", "خهڵکە"]
    assert "ئەەەەن" not in heh_spellings("ئههههن") and "کۆمەەە" not in heh_spellings("کۆمههه")


def test_sorani_rank_tells_kurdish_letters_from_arabic_stand_ins():
    # the same Ali-K / Ali-A slots read with Kurdish letters and with Arabic ones (not normalized)
    kurdish = "ئەگەر چاوەڕێی ئەوە بکەین کە نەخۆشییەکە بڵاوبێتەوە، دەبێ پێشتر خۆمان ئامادە بکەین"
    arabic = kurdish.translate(str.maketrans({"ە": "ة", "ی": "ي", "پ": "ث", "گ": "ط", "چ": "ض", "ۆ": "ؤ"}))
    assert sorani_rank(kurdish) > sorani_rank(arabic)
    assert sorani_rank(kurdish)[0]


def test_heh_spellings_count_teh_marbuta_as_ae():
    # word lists fold ة into ە, so ەة would pass as the ەە that Sorani does not write
    assert heh_spellings("بەهة") == []
    assert heh_spellings("بههة") == ["بەهة"]


# -- line languages ----------------------------------------------------------------------------------

MIXED = (
    "ئەم کتێبە باسی مێژووی کوردستان دەکات و زۆر گرنگە\n"
    "این کتاب درباره تاریخ ایران نوشته شده است و بسیار مهم است\n"
    "This book is about the history of the region and its people\n"
    "Page two\n"
    "کتێب\n"
    "هذا الكتاب عن تاريخ المنطقة وهو كتاب مهم جدا للقراء"
)


def test_parse_language_aliases_and_errors():
    from kurdpdf.text.language import bcp47, lcid, office_tag, parse_language

    assert [parse_language(v) for v in (None, "", "Farsi", "persian", "ku", "Sorani", "arabic", "none")] == [
        "auto", "auto", "fa", "fa", "ckb", "ckb", "ar", "off"
    ]  # fmt: skip
    with pytest.raises(ValueError, match="unknown language"):
        parse_language("klingon")
    assert bcp47("fas") == "fa" and bcp47("ckb") == "ckb" and bcp47("") == ""
    assert office_tag("fa", True) == "fa-IR" and office_tag("", True) == "ku-Arab-IQ"
    assert office_tag("de", False) == "de"
    assert lcid("ar", True) == 1025 and lcid("", True) == 1170 and lcid("", False) == 0


def test_mixed_page_line_languages():
    text, found = Orthography().page_lines(MIXED, None)
    # short lines take the page language of their own script: "Page two" is English, کتێب Kurdish
    assert found == ["ckb", "fas", "eng", "eng", "ckb", "arb"]
    lines = text.split("\n")
    assert lines[1] == MIXED.split("\n")[1]  # a Persian quote in a Kurdish book: no ئ added
    assert lines[5] == MIXED.split("\n")[5]  # Arabic stays as written


def test_forced_language_applies_to_arabic_script_lines_only():
    _, fa = Orthography(language="fa").page_lines(MIXED, None)
    assert fa == ["fas", "fas", "eng", "eng", "fas", "fas"]
    text, ckb = Orthography(language="ckb").page_lines(MIXED, None)
    assert ckb == ["ckb", "ckb", "eng", "eng", "ckb", "ckb"]
    assert "ئایران" in text and "الکتاب" in text  # every Arabic-script line is normalized as Sorani
    text, ar = Orthography(language="ar").page_lines(MIXED, None)
    assert ar[1] == "arb" and text.split("\n")[5] == MIXED.split("\n")[5]


def test_language_option_in_extract(tmp_path, sorani_font, ref_atlas):  # noqa: F811
    path = _shaped(tmp_path / "s.pdf", sorani_font, SORANI_SAMPLE)
    doc = KurdPDF(path, atlas=ref_atlas).extract()
    assert set(doc.pages[0].line_languages) == {"ckb"} and doc.pages[0].blocks[0].lang == "ckb"
    off = KurdPDF(path, atlas=ref_atlas, language="off").extract()
    assert off.pages[0].line_languages == [] and all(not b.lang for b in off.pages[0].blocks)
    plain = KurdPDF(path, atlas=ref_atlas, orthography=False).extract()
    assert set(plain.pages[0].line_languages) == {"ckb"}  # detected without normalizing
    with pytest.raises(ValueError):
        KurdPDF(path, language="xx")
