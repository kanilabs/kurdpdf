"""Exception types. Every error KurdPDF raises derives from :class:`KurdPDFError`."""


class KurdPDFError(Exception):
    """Base class for all KurdPDF errors."""

    exit_code = 1
    hint = ""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        if hint is not None:
            self.hint = hint


class InputError(KurdPDFError):
    """The input file cannot be used."""

    exit_code = 3


class NotAPDFError(InputError):
    hint = "Check that the file is a PDF; KurdPDF only reads PDF files."


class CorruptPDFError(InputError):
    hint = "The file is damaged. Try re-saving it from the original program, or repair it with `qpdf`."


class PasswordError(InputError):
    hint = "Pass the password with --password or the KURDPDF_PASSWORD environment variable."


class EncryptionError(InputError):
    hint = "This encryption method is not supported. Remove the encryption with the original program."


class EmptyDocumentError(InputError):
    hint = "The PDF has no pages."


class LimitError(InputError):
    hint = "Raise the limit with --max-pages / --max-file-mb or in the config file."


class ConfigError(KurdPDFError):
    exit_code = 4
    hint = "Fix the config file, or point KURDPDF_CONFIG at another one."


class OutputError(KurdPDFError):
    exit_code = 5
    hint = "Use --overwrite to replace existing files, or choose another --out folder."


class VerificationError(KurdPDFError):
    """``--strict``: a page scored below the verification threshold (FR-51)."""

    exit_code = 6
    hint = "Check the pages named above, lower --min-verification or --min-known-words, or run without --strict."
