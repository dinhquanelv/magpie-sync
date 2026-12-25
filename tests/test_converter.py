"""Tests for src/converter.py.

The HTML samples are cut from real articles; the number in each comment is the
article id. Attributes that do not matter to a test may be shortened.
"""

import pytest

from src.converter import convert_article, convert_html
from src.scraper import Article


def test_document_starts_with_title_and_article_url() -> None:
    url = "https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube"
    article = Article(
        id=360051014713,
        title="How to Use YouTube with OptiSigns",
        slug="360051014713-How-to-Use-YouTube",
        url=url,
        body_html="<p>Let's get started.</p>",
        updated_at="2026-11-25T18:07:32Z",
    )

    assert convert_article(article) == (
        "# How to Use YouTube with OptiSigns\n"
        "\n"
        f"Article URL: {url}\n"
        "\n"
        "Let's get started.\n"
    )


def test_heading_levels_are_kept_without_styling() -> None:
    # 360051014713
    html = (
        '<h3 id="h_01M678KRMAV7C3N35NFR85RMKE"><span style="color: #434343;">In this '
        'article</span></h3><h2 class="x" id="h_01M678KRMA6SDM5G942D4FAHDY">'
        "What You'll Need</h2>"
    )
    assert convert_html(html) == "### In this article\n\n## What You'll Need"


def test_heading_with_only_an_image_becomes_an_image() -> None:
    # 31860170199955
    html = (
        '<h4 id="h_01J4253EJPPRGWMTR1GE8S2QMJ"><strong><img alt="clover url request" '
        'src="https://support.optisigns.com/hc/article_attachments/31893086738707">'
        "</strong></h4><h4>\xa0</h4>"
    )
    assert convert_html(html) == (
        "![clover url request]"
        "(https://support.optisigns.com/hc/article_attachments/31893086738707)"
    )


def test_nested_list_inside_a_numbered_list() -> None:
    # 28598173096723, links removed
    html = (
        '<ol>\n<li data-list-item-id="e42a">\nIntroduction<ul><li data-list-item-id="e643">'
        'Schedules vs. Operational Schedules</li></ul>\n</li>\n<li data-list-item-id="ed05">'
        "Assigning</li>\n</ol>"
    )
    assert convert_html(html) == (
        "1. Introduction\n"
        "   - Schedules vs. Operational Schedules\n"
        "2. Assigning"
    )


def test_numbered_list_keeps_its_start_number() -> None:
    # 360034379693
    html = '<ol start="2"><li data-list-item-id="e9b4">Flash the image</li></ol>'
    assert convert_html(html) == "2. Flash the image"


@pytest.mark.parametrize(
    "href",
    [
        "https://support.optisigns.com/hc/en-us/articles/360021855653",
        "bonus.ly",  # 4408946045715
        "/hc/en-us/articles/360021855653#Setup",  # Made up: root-relative
    ],
)
def test_links_are_never_rewritten(href: str) -> None:
    html = f'<p>Some use <a href="{href}" target="_self">Bonusly</a>\xa0for chat</p>'
    assert convert_html(html) == f"Some use [Bonusly]({href}) for chat"


def test_link_inside_a_data_table_cell() -> None:
    # 55447693635731, which has no header cells
    html = (
        "<table>\n<tbody>\n<tr>\n<td>The line under the URL</td>\n<td>Your setup</td>\n</tr>\n"
        '<tr>\n<td>"Grafana Cloud."</td>\n<td><a href="#GrafanaCloud">Grafana Cloud</a></td>\n'
        "</tr>\n</tbody>\n</table>"
    )
    assert convert_html(html) == (
        "| The line under the URL | Your setup |\n"
        "| --- | --- |\n"
        '| "Grafana Cloud." | [Grafana Cloud](#GrafanaCloud) |'
    )


def test_linked_name_anchor_is_kept_before_its_heading() -> None:
    # 360051014713
    html = (
        '<ul><li><a href="#Troubleshooting">Troubleshooting</a></li></ul>'
        '<p><a name="Troubleshooting"></a></p><h2 id="h_01M6">Troubleshooting</h2>'
    )
    assert convert_html(html) == (
        "- [Troubleshooting](#Troubleshooting)\n"
        "\n"
        '<a name="Troubleshooting"></a>\n'
        "\n"
        "## Troubleshooting"
    )


def test_linked_heading_id_is_kept_as_an_anchor() -> None:
    # 55719322614803, without its duplicate <a name>
    html = '<p><a href="#Limits">Limits</a></p><h3 id="Limits"><span>Limits</span></h3>'
    assert convert_html(html) == (
        '[Limits](#Limits)\n\n<a name="Limits"></a>\n\n### Limits'
    )


def test_anchor_is_not_repeated_when_name_and_heading_id_match() -> None:
    # 55719322614803
    html = (
        '<p><a href="#Limits">Limits</a></p>'
        '<p><a name="Limits"></a></p><h3 id="Limits">Limits</h3>'
    )
    assert convert_html(html).count('<a name="Limits"></a>') == 1


def test_unlinked_anchors_are_removed() -> None:
    # 360051014713, without the link list
    html = '<p><a name="WhatYoullNeed"></a></p><h2 id="h_01M6">What You\'ll Need</h2>'
    assert convert_html(html) == "## What You'll Need"


def test_callout_with_wysiwyg_figure_becomes_a_blockquote() -> None:
    # 42307234534547
    html = (
        '<figure class="wysiwyg-table" style="width: 100%;"><table><tbody>\n'
        "<tr><td><strong>NOTE</strong></td></tr>\n"
        "<tr><td>The Color Picker is not available on certain browsers.</td></tr>\n"
        "</tbody></table></figure>"
    )
    assert convert_html(html) == (
        "> **NOTE**\n>\n> The Color Picker is not available on certain browsers."
    )


def test_callout_without_figure_becomes_a_blockquote() -> None:
    # 33468569218067
    html = (
        '<table style="width: 100%;">\n<colgroup> <col> </colgroup>\n<tbody>\n<tr>\n<td>\n'
        "<strong>NOTE: </strong>OptiSync is exclusive to <strong>Pro Plus</strong> plans.</td>"
        "\n</tr>\n</tbody>\n</table>"
    )
    assert convert_html(html) == (
        "> **NOTE:** OptiSync is exclusive to **Pro Plus** plans."
    )


def test_data_table_with_header_cells() -> None:
    # 52412502456083
    html = (
        "<table>\n<thead>\n<tr>\n<th>Scope</th>\n<th>What it's for</th>\n</tr>\n</thead>\n"
        "<tbody>\n<tr>\n<td><code>…/auth/admin.directory.device.chromeos</code></td>\n"
        "<td>Reads Meet hardware inventory.</td>\n</tr>\n</tbody>\n</table>"
    )
    assert convert_html(html) == (
        "| Scope | What it's for |\n"
        "| --- | --- |\n"
        "| `…/auth/admin.directory.device.chromeos` | Reads Meet hardware inventory. |"
    )


def test_merged_columns_repeat_the_value() -> None:
    # 29465595849235
    html = (
        '<table style="border-collapse: collapse;"><tbody>\n<tr><td colspan="2">'
        '<p class="wysiwyg-text-align-center"><strong>Canada</strong></p></td></tr>\n'
        "<tr>\n<td>Montreal, Quebec</td>\n<td>Toronto, Ontario</td>\n</tr>\n</tbody></table>"
    )
    assert convert_html(html) == (
        "| **Canada** | **Canada** |\n"
        "| --- | --- |\n"
        "| Montreal, Quebec | Toronto, Ontario |"
    )


def test_merged_rows_repeat_the_value() -> None:
    # Made up: no article uses rowspan yet
    html = (
        "<table><tr><th>Plan</th><th>Channel</th></tr>"
        '<tr><td rowspan="2">Pro</td><td>Email</td></tr><tr><td>Zoom</td></tr></table>'
    )
    assert convert_html(html) == (
        "| Plan | Channel |\n| --- | --- |\n| Pro | Email |\n| Pro | Zoom |"
    )


def test_code_block_keeps_line_breaks_and_indentation() -> None:
    # 39080869746067
    html = (
        '<pre>const body = {<br>  "grant_type": "client_credentials",<br>'
        '  "client_id": "&lt;CLIENT_ID&gt;"<br><br>};</pre>'
    )
    assert convert_html(html) == (
        "```\n"
        "const body = {\n"
        '  "grant_type": "client_credentials",\n'
        '  "client_id": "<CLIENT_ID>"\n'
        "\n"
        "};\n"
        "```"
    )


def test_code_block_keeps_its_language() -> None:
    # 4414553099667, shortened
    html = (
        '<pre><code class="language-json">mutation <span class="token">{</span><br>'
        "  pairDevice<br>}</code></pre>"
    )
    assert convert_html(html) == "```json\nmutation {\n  pairDevice\n}\n```"


def test_iframe_becomes_a_link() -> None:
    # 33382537925267
    html = (
        '<p><iframe src="//www.youtube-nocookie.com/embed/GyWZd10ure0" width="560" '
        'height="315" frameborder="0" allowfullscreen=""></iframe></p>'
    )
    assert "](https://www.youtube-nocookie.com/embed/GyWZd10ure0)" in convert_html(html)
    assert "<iframe" not in convert_html(html)


def test_video_becomes_a_link_with_its_title() -> None:
    # 57645638683411
    source = "https://support.optisigns.com/hc/article_attachments/57646490675987"
    html = (
        f'<p><video src="{source}" title="Introducing the New Designer" width="560" '
        'controls="controls" preload="metadata"></video></p>'
    )
    assert convert_html(html) == f"[Video: Introducing the New Designer]({source})"


def test_image_keeps_alt_text_and_relative_source() -> None:
    # 360024310813, with alt text added
    source = "/attachments/token/IZoaFRKd7k98GJXJ7VxJtvvd9/?name=inline-118732892.png"
    html = f'<p><img src="{source}" alt="PDF settings" data-original-height="729"></p>'
    assert convert_html(html) == f"![PDF settings]({source})"


def test_placeholder_is_unescaped_in_code() -> None:
    # 4407493404307
    html = "<pre>https://app.optisigns.com/signIn/&lt;accountId&gt;</pre>"
    assert convert_html(html) == (
        "```\nhttps://app.optisigns.com/signIn/<accountId>\n```"
    )


def test_placeholder_stays_visible_in_prose() -> None:
    # 52350277262483, with a different placeholder; a bare <accountId> is an HTML tag
    html = "<p><strong>Not granted for &lt;accountId&gt;.</strong></p>"
    assert convert_html(html) == r"**Not granted for \<accountId>.**"


def test_windows_path_keeps_its_backslashes() -> None:
    # 1500005467601: Markdown shows \[ as [, so that backslash must be escaped
    html = r"<p>C:\Users\[Your UserName]\AppData</p>"
    assert convert_html(html) == r"C:\Users\\[Your UserName]\AppData"


def test_edge_underscores_do_not_become_bold() -> None:
    # 55719322614803, with a snake_case name added
    html = "<p>names with __opti__ or field_name_one</p>"
    assert convert_html(html) == r"names with \_\_opti\_\_ or field_name_one"


def test_literal_entity_is_not_decoded() -> None:
    # 4414355658899: readers must see "&amp;action"
    html = "<p>Your-Public-URL&amp;amp;action=embedview</p>"
    assert convert_html(html) == "Your-Public-URL&amp;amp;action=embedview"


def test_space_inside_a_blank_link_is_kept() -> None:
    # 42830652820115
    url = "https://support.optisigns.com/hc/en-us/articles/42087942047379"
    html = f'<p>see our<a href="{url}"> </a><a href="{url}">Getting Started</a> guide.</p>'
    assert convert_html(html) == f"see our [Getting Started]({url}) guide."


def test_same_html_always_gives_the_same_markdown() -> None:
    html = (
        '<p><a href="#B">B</a> <a href="#A">A</a></p><h2 id="A">A</h2><h2 id="B">B</h2>'
        "<table><tr><td>TIP</td></tr><tr><td>Text</td></tr></table>"
    )
    assert len({convert_html(html) for _ in range(5)}) == 1
