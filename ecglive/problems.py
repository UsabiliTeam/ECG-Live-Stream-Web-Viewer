"""User-facing problems as a code plus values, so each browser can show them in its own language (web/i18n.json, 'problem.<code>').

Interface
    raise Problem("alias_taken", alias="p1", id="1496B436")    a ValueError; .code, .params
    p.as_dict() -> {"code": str, "params": {...}}              what goes to the browser (HTTP error body, 'error' and 'scan' messages)

Every code used in the package must have a text in every language of web/i18n.json, with the same {placeholders}
(tests/test_i18n.py checks this).
"""


class Problem(ValueError):
    def __init__(self, code, **params):
        super().__init__(f"{code} {params}" if params else code)
        self.code = code
        self.params = params

    def as_dict(self):
        return {"code": self.code, "params": self.params}
