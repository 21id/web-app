"""Values written to CSV files that people open in a spreadsheet."""

import re

# A spreadsheet reads a cell starting with =, +, - or @ as a formula. In ru and uz
# locales Excel splits cells at ";" rather than ",", so every place where a cell
# could start counts, also behind spaces and quotes.
_FORMULA = re.compile(r"""(^|[;,\t\r\n])(?=[\s"]*[=+\-@]|[\t\r])""")


def cell(value):
    """`value` as text that no locale reads as a formula."""
    return _FORMULA.sub(r"\1'", str(value or ""))
