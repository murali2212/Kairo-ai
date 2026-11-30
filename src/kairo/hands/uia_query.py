"""UI Automation query parsing, element matching and stable element refs (pure).

Query syntax for ``uia.find``:

* ``key:value`` pairs: ``role:button``, ``name:"Save as"``, ``id:SaveBtn``
  (also ``automationid:``/``aid:``), ``class:Edit``, ``exact:true``.
* free words: a known role word at the start or end ("Save button",
  "button Save") sets the role; the remaining words are a case-insensitive
  substring of the element name. ``="Save"`` asks for an exact name.

Element refs look like ``uia:<window handle>:<element path>`` where the path
is backend-specific (a UIA runtime id on Windows, a node id in the fake).
"""

from __future__ import annotations

import re
import shlex

from kairo.hands.api import UiaQuery, UIElement

# spoken/role word -> normalized role (UIA ControlType name, lower-case, no
# "Control" suffix)
ROLE_ALIASES: dict[str, str] = {
    "button": "button",
    "btn": "button",
    "splitbutton": "splitbutton",
    "edit": "edit",
    "field": "edit",
    "textbox": "edit",
    "input": "edit",
    "box": "edit",
    "text": "text",
    "label": "text",
    "link": "hyperlink",
    "hyperlink": "hyperlink",
    "menu": "menu",
    "menuitem": "menuitem",
    "menubar": "menubar",
    "checkbox": "checkbox",
    "check": "checkbox",
    "radio": "radiobutton",
    "radiobutton": "radiobutton",
    "tab": "tabitem",
    "tabitem": "tabitem",
    "list": "list",
    "listitem": "listitem",
    "item": "listitem",
    "combobox": "combobox",
    "dropdown": "combobox",
    "slider": "slider",
    "document": "document",
    "window": "window",
    "pane": "pane",
    "tree": "tree",
    "treeitem": "treeitem",
    "toolbar": "toolbar",
    "image": "image",
    "icon": "image",
}
_MULTI = {"menu item": "menuitem", "list item": "listitem", "check box": "checkbox"}
_MULTI.update(
    {
        "combo box": "combobox",
        "text box": "textbox",
        "tab item": "tabitem",
        "radio button": "radiobutton",
        "split button": "splitbutton",
        "tree item": "treeitem",
        "menu bar": "menubar",
        "drop down": "dropdown",
    }
)
_KEYS = {
    "role": "role",
    "type": "role",
    "name": "name",
    "id": "automation_id",
    "aid": "automation_id",
    "automationid": "automation_id",
    "class": "class_name",
    "classname": "class_name",
    "exact": "exact",
}


def normalize_role(role: str) -> str:
    key = re.sub(r"control$", "", role.strip().lower().replace(" ", ""))
    return ROLE_ALIASES.get(key, key)


def parse_uia_query(text: str) -> UiaQuery:
    """Parse a ``uia.find`` query (see module docstring)."""
    raw = (text or "").strip()
    if not raw:
        return UiaQuery()
    lowered = raw
    for multi, single in _MULTI.items():
        lowered = re.sub(rf"\b{multi}\b", single, lowered, flags=re.I)
    try:
        tokens = shlex.split(lowered)
    except ValueError:  # unbalanced quotes: treat as plain words
        tokens = lowered.replace('"', " ").replace("'", " ").split()
    fields: dict[str, str] = {}
    words: list[str] = []
    exact = False
    for tok in tokens:
        key, sep, value = tok.partition(":")
        if sep and key.lower() in _KEYS and value:
            fields[_KEYS[key.lower()]] = value
        elif sep and key.lower() in _KEYS:
            continue
        elif tok.startswith("=") and len(tok) > 1:
            fields["name"] = tok[1:]
            exact = True
        else:
            words.append(tok)
    if "role" not in fields and words:
        if words[-1].lower() in ROLE_ALIASES and len(words) > 1:
            fields["role"] = words.pop()
        elif words[0].lower() in ROLE_ALIASES:
            fields["role"] = words.pop(0)
    if words and "name" not in fields:
        fields["name"] = " ".join(words)
    exact = exact or fields.pop("exact", "").lower() in ("1", "true", "yes")
    return UiaQuery(
        role=normalize_role(fields.get("role", "")),
        name=" ".join(fields.get("name", "").split()),
        automation_id=fields.get("automation_id", ""),
        class_name=fields.get("class_name", ""),
        exact=exact,
    )


def element_matches(el: UIElement, q: UiaQuery) -> bool:
    if q.role and normalize_role(el.role) != q.role:
        return False
    if q.automation_id and el.automation_id.lower() != q.automation_id.lower():
        return False
    if q.class_name and el.class_name.lower() != q.class_name.lower():
        return False
    if q.name:
        name = " ".join(el.name.split()).casefold()
        want = q.name.casefold()
        if q.exact and name != want:
            return False
        if not q.exact and want not in name:
            return False
    return True


def match_rank(el: UIElement, q: UiaQuery) -> int:
    """Lower is better: exact name first, then prefix, then substring."""
    if not q.name:
        return 0
    name = " ".join(el.name.split()).casefold()
    want = q.name.casefold()
    return 0 if name == want else 1 if name.startswith(want) else 2


def make_ref(window: int, path: str) -> str:
    return f"uia:{int(window)}:{path}"


def parse_ref(ref: str) -> tuple[int, str]:
    """``(window handle, path)`` from a ref; ``ValueError`` if malformed."""
    m = re.fullmatch(r"uia:(\d+):([\w.\-]+)", (ref or "").strip())
    if not m:
        raise ValueError(f"not a UI element reference: {ref!r}")
    return int(m.group(1)), m.group(2)


__all__ = [
    "ROLE_ALIASES",
    "element_matches",
    "make_ref",
    "match_rank",
    "normalize_role",
    "parse_ref",
    "parse_uia_query",
]
