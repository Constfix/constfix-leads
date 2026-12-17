"""Local bench shim (pip blocked): docstring_parser.parse surface only."""
class Docstring:
    def __init__(self):
        self.short_description = ""
        self.long_description = ""
        self.params = []
        self.returns = None
        self.description = ""


def parse(text=None, *a, **k):
    d = Docstring()
    d.short_description = (text or "").strip().split("\n")[0]
    d.description = (text or "").strip()
    return d


class DocstringParam:
    def __init__(self, arg_name="", description="", type_name=None, is_optional=None, default=None):
        self.arg_name, self.description, self.type_name = arg_name, description, type_name
        self.is_optional, self.default = is_optional, default
