"""Convert help center articles from HTML to clean Markdown."""

import copy
import html
import re
from urllib.parse import unquote

from bs4 import BeautifulSoup, Tag
from markdownify import ATX, MarkdownConverter

from src.scraper import Article

HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
BOLD_ITALIC = ("strong", "b", "em", "i")
STYLING_ONLY = ("span", "u", "font")
PLAIN_CODE_LANGUAGE = "auto"

_ZERO_WIDTH = re.compile("[\u200b\ufeff]")
_TAG_LIKE = re.compile(r"<(?=[A-Za-z/!?])")
_ENTITY_LIKE = re.compile(r"&(?=#?\w+;)")
_ESCAPING_BACKSLASH = re.compile(r"\\(?=[!-/:-@\[-`{-~])")  # Before punctuation
_EDGE_UNDERSCORE = re.compile(r"(?<![^\W_])_|_(?![^\W_])")  # snake_case is safe
_FENCE = re.compile(r"^(?:[\s>]|[-*+] |\d+\. )*(`{3,})")


def convert_article(article: Article) -> str:
    """Return the Markdown document for an article."""
    body = convert_html(article.body_html)
    return f"# {article.title}\n\nArticle URL: {article.url}\n\n{body}\n"


def convert_html(body_html: str) -> str:
    """Return the Markdown for an article body."""
    soup = BeautifulSoup(body_html, "html.parser")
    _normalize_text(soup)
    _clean_inline_tags(soup)
    _replace_embeds(soup)
    _clean_anchors(soup)
    _clean_headings(soup)
    _clean_lists(soup)
    _convert_one_column_tables(soup)
    return _tidy_blank_lines(_ArticleConverter().convert_soup(soup))


class _ArticleConverter(MarkdownConverter):
    class Options:
        autolinks = False
        bullets = "-"
        escape_underscores = False
        heading_style = ATX

    def escape(self, text: str, parent_tags: set[str]) -> str:
        """Escape only the characters that Markdown would drop or restyle."""
        text = _ESCAPING_BACKSLASH.sub(r"\\\\", text)
        text = _ENTITY_LIKE.sub("&amp;", text)
        text = super().escape(text, parent_tags)
        text = _EDGE_UNDERSCORE.sub(r"\\_", text)
        return _TAG_LIKE.sub(r"\\<", text)  # Placeholders such as <accountId>

    def convert_a(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        if el.get("name") and not el.get("href"):
            return f'<a name="{html.escape(el["name"])}"></a>{text}'
        return super().convert_a(el, text, parent_tags)

    def convert_img(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        source = el.get("src")
        if not source:
            return ""
        alt = " ".join((el.get("alt") or "").split())
        alt = alt.replace("[", r"\[").replace("]", r"\]")
        return f"![{alt}]({source})"

    def convert_pre(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        code = _code_text(el).strip("\n")
        if not code.strip():
            return ""
        longest_run = max((len(run) for run in re.findall("`+", code)), default=0)
        fence = "`" * max(3, longest_run + 1)
        return f"\n\n{fence}{_code_language(el)}\n{code}\n{fence}\n\n"

    def convert_table(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        rows = [[self._cell_text(cell) for cell in row] for row in _table_grid(el)]
        if not any(any(row) for row in rows):
            return ""
        width = max(len(row) for row in rows)
        lines = [_table_line(row + [""] * (width - len(row))) for row in rows]
        lines.insert(1, _table_line(["---"] * width))
        return "\n\n" + "\n".join(lines) + "\n\n"

    def _cell_text(self, cell: Tag | None) -> str:
        """Return a cell as one line, with <br> between its blocks."""
        if cell is None:
            return ""
        block = copy.copy(cell)
        block.name = "div"  # Keep paragraphs and lists on separate lines
        for heading in block.find_all(HEADINGS):
            heading.name = "p"
        lines = (line.strip() for line in self.process_tag(block).splitlines())
        return "<br>".join(line for line in lines if line).replace("|", r"\|")


def _normalize_text(soup: BeautifulSoup) -> None:
    for text in soup.find_all(string=re.compile("[\xa0\u200b\ufeff]")):
        text.replace_with(_ZERO_WIDTH.sub("", text.replace("\xa0", " ")))


def _clean_inline_tags(soup: BeautifulSoup) -> None:
    """Drop styling, blank links and empty bold/italic; merge split bold/italic."""
    for tag in soup.find_all(STYLING_ONLY):
        tag.unwrap()
    for link in soup.find_all("a", href=True):
        if not link.get_text(strip=True) and not link.find(["img", "iframe", "video"]):
            link.unwrap()
    for tag in soup.find_all(BOLD_ITALIC):
        if (
            not tag.get_text(strip=True)
            or tag.find_parent(tag.name)
            or _is_glued_punctuation(tag)
        ):
            tag.unwrap()
    for tag in soup.find_all(BOLD_ITALIC):
        while isinstance(tag.next_sibling, Tag) and tag.next_sibling.name == tag.name:
            following = tag.next_sibling.extract()
            tag.extend(list(following.contents))
    soup.smooth()


def _is_glued_punctuation(tag: Tag) -> bool:
    """Match bold like "word<b>.</b>", which Markdown shows as literal asterisks."""
    if any(character.isalnum() for character in tag.get_text()):
        return False
    before = tag.previous_sibling.get_text() if tag.previous_sibling else ""
    after = tag.next_sibling.get_text() if tag.next_sibling else ""
    return before[-1:].isalnum() or after[:1].isalnum()


def _replace_embeds(soup: BeautifulSoup) -> None:
    """Replace iframes and videos with plain links to their source."""
    for embed in soup.find_all(["iframe", "video"]):
        source = embed.get("src")
        if not source:
            embed.decompose()
            continue
        if source.startswith("//"):
            source = f"https:{source}"
        link = soup.new_tag("a", href=source)
        title = embed.get("title")
        link.string = f"Video: {title}" if title else "Embedded content"
        embed.replace_with(link)


def _clean_anchors(soup: BeautifulSoup) -> None:
    """Keep one anchor for each name that a link in the same article points to."""
    missing = _linked_fragments(soup)
    for anchor in soup.find_all("a", attrs={"name": True}, href=False):
        if anchor["name"] not in missing:
            anchor.unwrap()
            continue
        missing.remove(anchor["name"])
        heading = anchor.find_parent(HEADINGS)
        if heading:
            _insert_anchor_before(soup, heading, anchor["name"])
            anchor.unwrap()
    for heading in soup.find_all(HEADINGS, id=True):
        if heading["id"] in missing:
            missing.remove(heading["id"])
            _insert_anchor_before(soup, heading, heading["id"])


def _linked_fragments(soup: BeautifulSoup) -> set[str]:
    fragments = {link["href"][1:] for link in soup.select('a[href^="#"]')}
    return fragments | {html.unescape(unquote(fragment)) for fragment in fragments}


def _insert_anchor_before(soup: BeautifulSoup, heading: Tag, name: str) -> None:
    paragraph = soup.new_tag("p")
    paragraph.append(soup.new_tag("a", attrs={"name": name}))
    heading.insert_before(paragraph)


def _clean_headings(soup: BeautifulSoup) -> None:
    """Move images out of headings and drop headings without text."""
    for heading in soup.find_all(HEADINGS):
        images = heading.find_all("img")
        if images:
            paragraph = soup.new_tag("p")
            paragraph.extend([image.extract() for image in images])
            heading.insert_after(paragraph)
        if not heading.get_text(strip=True):
            heading.decompose()


def _clean_lists(soup: BeautifulSoup) -> None:
    """Move lists placed directly inside a list into the previous item."""
    for nested in soup.select("ul > ul, ul > ol, ol > ul, ol > ol"):
        item = nested.find_previous_sibling("li")
        if item:
            item.append(nested.extract())


def _convert_one_column_tables(soup: BeautifulSoup) -> None:
    """Turn callouts and other one-column boxes into blockquotes."""
    for table in soup.find_all("table"):
        rows = [_row_cells(row) for row in table.find_all("tr")]
        if max((len(cells) for cells in rows), default=0) > 1:
            continue
        quote = soup.new_tag("blockquote")
        for cell in (cell for cells in rows for cell in cells):
            cell.name = "div"
            quote.append(cell.extract())
        table.replace_with(quote)


def _row_cells(row: Tag) -> list[Tag]:
    return row.find_all(["td", "th"], recursive=False)


def _table_grid(table: Tag) -> list[list[Tag | None]]:
    """Return the cells by row, repeating merged cells in every slot they cover."""
    rows = table.find_all("tr")
    slots: dict[tuple[int, int], Tag] = {}
    for row_index, row in enumerate(rows):
        column = 0
        for cell in _row_cells(row):
            while (row_index, column) in slots:
                column += 1
            row_end = min(row_index + _span(cell, "rowspan"), len(rows))
            column_end = column + _span(cell, "colspan")
            for covered_row in range(row_index, row_end):
                for covered_column in range(column, column_end):
                    slots[covered_row, covered_column] = cell
            column = column_end
    width = max((column for _, column in slots), default=-1) + 1
    return [[slots.get((r, c)) for c in range(width)] for r in range(len(rows))]


def _span(cell: Tag, attribute: str) -> int:
    value = str(cell.get(attribute, "1"))
    return max(int(value), 1) if value.isdecimal() else 1


def _table_line(cells: list[str]) -> str:
    return f"| {' | '.join(cells)} |"


def _code_text(pre: Tag) -> str:
    pre = copy.copy(pre)
    for line_break in pre.find_all("br"):
        line_break.replace_with("\n")
    return pre.get_text()


def _code_language(pre: Tag) -> str:
    code = pre.find("code")
    for name in code.get("class", []) if code else []:
        language = name.removeprefix("language-")
        if language != name and language != PLAIN_CODE_LANGUAGE:
            return language
    return ""


def _tidy_blank_lines(markdown: str) -> str:
    """Collapse blank lines and trailing spaces, leaving code blocks untouched."""
    lines: list[str] = []
    fence = ""
    for line in markdown.split("\n"):
        match = _FENCE.match(line)
        if fence:
            if match and match[1] == fence:
                fence = ""
            lines.append(line)
            continue
        if match:
            fence = match[1]
        if not line.strip():
            if not lines or not lines[-1]:
                continue
            lines[-1] = lines[-1].rstrip()  # No hard break before a blank line
            line = ""
        lines.append(line)
    return "\n".join(lines).strip()
