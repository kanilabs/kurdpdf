import pytest

from kurdpdf.model import FontClass
from kurdpdf.pdf.census import classify_font, has_symbol_cmap


def cls(chars, name="X", embedded=True, loadable=True, **kw):
    return classify_font(chars, name=name, embedded=embedded, loadable=loadable, **kw)[0]


@pytest.mark.parametrize(
    ("chars", "expected"),
    [
        ("کوردستان وڵات", FontClass.C1),
        ("ﮐﻮﺭﺩﺳﺘﺎﻥ ﻭﻻﺕ", FontClass.C3),
        ("��� ab", FontClass.C2),
        ("", FontClass.C2),
        ("Hello world", FontClass.LATIN),
        ("ÆÉÊ ÌÍÎ ÏÐÑ", FontClass.C4),
        ("   ", FontClass.UNUSED),
        ("", FontClass.UNUSED),
        ("“”–—", FontClass.LATIN),
    ],
)
def test_classes_from_text_evidence(chars, expected):
    assert cls(chars) == expected


def test_legacy_name_breaks_ties_only_with_matching_evidence():
    assert cls("abc", name="Ali_K_Sahifa") == FontClass.C4
    assert cls("کورد", name="Ali_K_Sahifa") == FontClass.C1  # Arabic evidence wins over the name


def test_opaque_mstt_with_subset_tag():
    assert cls("��", name="MBPLVE+MSTT31c44700") == FontClass.C5


def test_unloadable_arabic_font_is_c6():
    assert cls("کورد", loadable=False, embedded=False) == FontClass.C6


def test_symbol_cmap_means_legacy():
    assert cls("abc", symbol_cmap=True) == FontClass.C4
    assert has_symbol_cmap({0xF041, 0xF042, 0x20})
    assert not has_symbol_cmap({0x41, 0x42})
    assert not has_symbol_cmap(set())
