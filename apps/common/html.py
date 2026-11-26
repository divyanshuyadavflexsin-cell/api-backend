"""Cleaning HTML written in the rich text editors (CMS pages, mail templates, custom mails).

Laravel saved whatever HTML came in and the admin and the storefront then drew it with `innerHTML` / `{!! !!}`: a
script in a CMS page ran for every visitor, and a name with markup in it ran inside every mail. Here the HTML is
reduced to what the editor can make (text styles, links, lists, tables, pictures) before it is saved or sent."""

import re

import nh3

_TRAILING_EMPTY = re.compile(r"(?:<p>\s*</p>\s*)+$")

TAGS = {
    "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "b", "em", "i", "u", "s", "sub", "sup",
    "blockquote", "pre", "code", "ul", "ol", "li", "a", "img", "figure", "figcaption", "span", "div",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td", "colgroup", "col",
}  # fmt: skip
ATTRIBUTES = {
    "a": {"href", "title", "target"},
    "img": {"src", "alt", "title", "width", "height"},
    "th": {"colspan", "rowspan"},
    "td": {"colspan", "rowspan"},
    "col": {"span"},
    "ol": {"start"},
}
URL_SCHEMES = {"http", "https", "mailto", "tel"}


def clean_html(html: str | None) -> str:
    """The HTML without scripts, event handlers, styles or unknown tags. Links open safely in a new tab."""
    cleaned = nh3.clean(
        html or "",
        tags=TAGS,
        attributes=ATTRIBUTES,
        url_schemes=URL_SCHEMES,
        link_rel="noopener noreferrer",
        strip_comments=True,
    )
    return _TRAILING_EMPTY.sub("", cleaned)  # the editor leaves an empty paragraph after a list or a table


def plain_text(html: str | None) -> str:
    """The words of some HTML, for the text version of a mail and for 'is there anything written' checks."""
    return nh3.clean(html or "", tags=set(), attributes={}).replace("&nbsp;", " ").strip()


def has_content(html: str | None) -> bool:
    """Whether the HTML shows anything: words or a picture (an empty paragraph does not count)."""
    cleaned = clean_html(html)
    return bool(plain_text(cleaned)) or "<img" in cleaned
