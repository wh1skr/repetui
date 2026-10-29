import pytest

from repetui.presentation import (
    AVReference,
    CardTemplateIdentity,
    RawCardContent,
    SourceField,
    TemplateFieldProfile,
    present_card,
)

IDENTITY = CardTemplateIdentity(
    note_type_id=17,
    note_type_name="Japanese",
    template_ordinal=1,
    template_name="Kanji meaning",
)


@pytest.mark.parametrize(
    ("html", "expected"),
    [("<u>猫</u>と猫", ((0, 1),)), ("猫と<u>猫</u>", ((2, 3),))],
)
def test_repeated_text_keeps_underline_on_its_original_occurrence(html, expected) -> None:
    card = present_card(RawCardContent(IDENTITY, html, "answer"))
    assert card.front.text == "猫と猫"
    assert card.front.sections[0].underlines == expected


def test_structural_label_compaction_keeps_marks_without_matching_rendered_text() -> None:
    card = present_card(raw(
        "question",
        "<h2>Example:</h2><u>猫[ねこ]</u><h2>Example:</h2>猫[びょう]",
    ))
    first, second = card.back.sections
    assert first.text == second.text == "Example: 猫"
    assert first.underlines == ((9, 10),)
    assert second.underlines == ()
    assert first.furigana == ((9, 10, "ねこ"),)
    assert second.furigana == ((9, 10, "びょう"),)


def test_heading_body_retains_partial_underline_spanning_section_edges() -> None:
    card = present_card(raw("question", "<u><h2>First</h2>猫<h2>Second</h2>犬</u>"))
    first, second = card.back.sections
    assert first.text == "猫"
    assert second.text == "犬"
    assert first.underlines == second.underlines == ((0, 1),)


def raw(front: str, back: str, *fields: SourceField) -> RawCardContent:
    return RawCardContent(IDENTITY, front, back, fields)


@pytest.mark.parametrize("prefix", ['<hr id="answer">', '<div>question</div>', ''])
def test_answer_css_underlines_without_saved_field_profile(prefix: str) -> None:
    card = present_card(RawCardContent(
        IDENTITY,
        "<div>question</div>",
        prefix + '<div>入り<span class="grammar-phrase">そうもない</span>。</div>'
        '<p>It is <span class="grammar-meaning">very unlikely</span> to fit.</p>',
        card_css=".grammar-phrase,.grammar-meaning{text-decoration:underline}",
    ))

    underlined = {
        section.text[start:end]
        for section in card.back.sections
        for start, end in section.underlines
    }
    assert underlined == {"そうもない", "very unlikely"}
    assert not any(section.underlines for section in card.front.sections)


@pytest.fixture
def kanji_model_card() -> RawCardContent:
    front = (
        '<div class="kanji">粋</div>'
        '<div class="quest">Kanji <b>Meaning</b></div>'
        '<div class="input">[[type:sort_id]]</div>'
    )
    back_only = """
    <br><span><b>Meaning:</b> Stylish</span><br>
    <span><b>On&apos;yomi:</b></span> すい
    <span><b>Kun&apos;yomi:</b></span> いき<br>
    <span><b>Radicals:</b></span> 米, 九, 十 (rice, nine, cross)<br><br>
    <u><span><b>Meaning Mnemonic</b></span></u><br><br>
    <span>mnemonic paragraph<br><br><i>meaning info</i></span><br><br>
    <u><span><b>Reading Mnemonic</b></span></u><br><br>
    <span>reading paragraph<br><br><i>reading info</i></span>
    """
    return RawCardContent(
        CardTemplateIdentity(204, "kanji Model", 0, "Recognition"),
        front,
        front + back_only,
        (
            SourceField("meaning", "Stylish"),
            SourceField("on_yomi", "すい"),
            SourceField("kun_yomi", "いき"),
            SourceField("radicals", "米, 九, 十 (rice, nine, cross)"),
            SourceField("meaning_mnemonic", "mnemonic paragraph"),
            SourceField("reading_mnemonic", "reading paragraph"),
        ),
    )


def test_preserves_side_secrecy_and_removes_duplicated_front_side() -> None:
    card = present_card(
        raw(
            "<div>葬</div>",
            '<div>葬</div><hr id="answer"><div>そう — burial</div>',
            SourceField("Expression", "葬"),
            SourceField("Mnemonic", "Flowers mark a grave"),
        )
    )

    assert card.identity == IDENTITY
    assert card.front.text == "葬"
    assert "burial" not in card.front.text
    assert "Flowers" not in card.front.text
    assert card.back.text == "そう — burial"
    assert "葬" not in card.back.text


def test_extracts_ordered_stable_sections_from_a_multisection_back() -> None:
    card = present_card(
        raw(
            "葬",
            """葬<hr id=answer>
            <h2>Reading</h2><p>そう</p>
            <h2>Meaning</h2><p>burial; interment</p>
            <h2>Mnemonic</h2><p>Flowers laid upon a grave.</p>
            """,
        )
    )

    assert [section.label for section in card.back.sections] == [
        "Reading",
        "Meaning",
        "Mnemonic",
    ]
    assert [section.id for section in card.back.sections] == [
        "back:heading:reading",
        "back:heading:meaning",
        "back:heading:mnemonic",
    ]
    assert "Flowers laid upon a grave." in card.back.text


def test_extracts_realistic_kanji_label_and_underlined_sections_losslessly(
    kanji_model_card: RawCardContent,
) -> None:
    card = present_card(kanji_model_card)

    assert [section.label for section in card.back.sections] == [
        "Meaning",
        "On'yomi",
        "Kun'yomi",
        "Radicals",
        "Meaning Mnemonic",
        "Reading Mnemonic",
    ]
    assert [section.id for section in card.back.sections] == [
        "back:label:meaning",
        "back:label:on-yomi",
        "back:label:kun-yomi",
        "back:label:radicals",
        "back:heading:meaning-mnemonic",
        "back:heading:reading-mnemonic",
    ]
    assert [section.source_label for section in card.back.sections] == [
        "meaning",
        "on_yomi",
        "kun_yomi",
        "radicals",
        "meaning_mnemonic",
        "reading_mnemonic",
    ]
    assert " ".join(card.back.text.split()) == (
        "Meaning: Stylish On'yomi: すい Kun'yomi: いき "
        "Radicals: 米, 九, 十 (rice, nine, cross) "
        "Meaning Mnemonic mnemonic paragraph meaning info "
        "Reading Mnemonic reading paragraph reading info"
    )
    assert "Kanji Meaning" not in card.back.text


def test_note_fields_can_identify_sections_but_never_supply_display_content() -> None:
    card = present_card(
        raw(
            "<div>葬</div>",
            "葬<hr id=answer><div>そう</div><div>burial</div>",
            SourceField("Reading", "そう"),
            SourceField("Meaning", "burial"),
            SourceField("Hidden", "must never leak"),
        )
    )

    assert [section.source_label for section in card.back.sections] == [
        "Reading",
        "Meaning",
    ]
    assert "must never leak" not in card.front.text + card.back.text


def test_represents_ruby_lists_tables_code_math_typed_answers_and_media() -> None:
    card = present_card(
        raw(
            """
            <ruby>言葉<rt>ことば</rt></ruby>
            <input id="typeans" type="text">
            """,
            """<hr id=answer>
            <ul><li>first</li><li>second</li></ul>
            <table><tr><th>A</th><th>B</th></tr><tr><td>一</td><td>二</td></tr></table>
            <pre><code>if ready:\n    review()</code></pre>
            <anki-mathjax>x^2 + y^2</anki-mathjax>
            <img src="diagram.png" alt="memory diagram">
            [sound:voice.mp3]
            """,
        )
    )

    assert "言葉" in card.front.text
    assert "ことば" not in card.front.text
    assert card.front.sections[0].furigana == ((0, 2, "ことば"),)
    assert "[type answer]" in card.front.text
    assert "• first" in card.back.text
    assert "A │ B" in card.back.text
    assert "if ready:\n    review()" in card.back.text
    assert "[math: x^2 + y^2]" in card.back.text
    assert "[image: memory diagram]" in card.back.text
    assert "[audio: voice.mp3]" in card.back.text


def test_bracket_and_ruby_furigana_keep_each_reading_on_its_base() -> None:
    card = present_card(
        raw(
            "道[みち]と<ruby>道<rt>どう</rt></ruby>を読む。",
            "<hr id=answer><u>気[き]をつける</u>",
        )
    )

    assert card.front.text == "道と道を読む。"
    assert card.front.sections[0].furigana == (
        (0, 1, "みち"),
        (2, 3, "どう"),
    )
    assert card.back.text == "気をつける"
    assert card.back.sections[0].furigana == ((0, 1, "き"),)
    assert card.back.sections[0].underlines == ((0, 5),)


def test_grammar_field_profile_hides_reading_annotations_but_keeps_emphasis() -> None:
    sentence = "道[みち]を 間違[まちが]えたような 気[き]がします。"
    card = present_card(
        RawCardContent(
            IDENTITY,
            sentence,
            f'<span class="grammar-phrase">{sentence}</span>',
            (
                SourceField("Sentence", sentence),
                SourceField("Answer", f'<span class="grammar-phrase">{sentence}</span>'),
            ),
            card_css=".grammar-phrase { text-decoration: underline; }",
        ),
        TemplateFieldProfile(("Sentence",), ("Answer",)),
    )

    assert card.front.text == "道を 間違えたような 気がします。"
    assert [reading for _start, _end, reading in card.front.sections[0].furigana] == [
        "みち",
        "まちが",
        "き",
    ]
    assert card.back.text == card.front.text
    assert card.back.sections[0].underlines == ((0, len(card.back.text)),)


def test_resolves_indexed_anki_av_and_html_source_fallbacks() -> None:
    card = present_card(
        RawCardContent(
            IDENTITY,
            "[anki:play:q:0]",
            (
                "<hr id=answer>[anki:play:a:0] [anki:play:a:1] "
                '<audio><source src="spoken-answer.ogg?cache=1"></audio>'
            ),
            front_av=(AVReference("audio", "front.mp3"),),
            back_av=(
                AVReference("audio", "大人_b.mp3"),
                AVReference("text to speech", "ja_JP"),
            ),
        )
    )

    assert card.front.text == "[audio: front.mp3]"
    assert card.back.text == (
        "[audio: 大人_b.mp3] [text to speech: ja_JP] [audio: spoken-answer.ogg]"
    )


def test_media_only_and_unknown_html_have_complete_deterministic_fallbacks() -> None:
    media = present_card(raw('<img src="map.png">', "<hr id=answer>[sound:a.mp3]"))
    unknown = present_card(
        raw("<mystery>front <unknown>inside</unknown></mystery>", "<odd>back</odd>")
    )

    assert media.front.text == "[image: map.png]"
    assert media.back.text == "[audio: a.mp3]"
    assert unknown.front.text == "front inside"
    assert unknown.back.text == "back"
    assert len(unknown.back.sections) == 1
    assert unknown.back.sections[0].label == "Answer"


def test_image_occurrences_keep_source_order_when_answer_repeats_question() -> None:
    front = 'Prompt <img src="one%20pic.png" alt="first"> then <img src="two.png">'
    back = front + '<div>Answer <img src="answer.png"> after</div>'
    card = present_card(raw(front, back))

    front_section = card.front.sections[0]
    back_section = card.back.sections[0]
    assert [image.source for image in front_section.images] == ["one%20pic.png", "two.png"]
    assert [image.source for image in back_section.images] == ["answer.png"]
    assert [front_section.text[image.start:image.end] for image in front_section.images] == [
        "[image: first]", "[image: two.png]"
    ]
    assert back_section.text[back_section.images[0].start:back_section.images[0].end] == (
        "[image: answer.png]"
    )


def test_image_occurrences_follow_saved_field_profile_and_skip_hidden_html() -> None:
    card = present_card(
        RawCardContent(
            IDENTITY,
            '<div hidden><img src="secret.png"></div><img src="front.png">',
            '<hr id=answer><img src="back.png">',
            (
                SourceField("Question", '<img src="front.png">'),
                SourceField("Answer", '<img src="back.png">'),
            ),
        ),
        TemplateFieldProfile(("Question",), ("Answer",)),
    )

    assert [image.source for section in card.front.sections for image in section.images] == [
        "front.png"
    ]
    assert [image.source for section in card.back.sections for image in section.images] == [
        "back.png"
    ]


def test_latex_image_keeps_text_fallback_without_picture_reference() -> None:
    card = present_card(raw('<img class="latex" src="formula.png">', "answer"))
    assert card.front.text == "[math: formula.png]"
    assert card.front.sections[0].images == ()


def test_heading_picture_falls_back_without_losing_its_source() -> None:
    card = present_card(raw("question", '<h2><img src="heading.png"></h2>answer'))
    assert [image.source for section in card.back.sections for image in section.images] == [
        "heading.png"
    ]


def test_hidden_content_stays_hidden_and_empty_back_does_not_repeat_front() -> None:
    card = present_card(
        raw(
            'visible<div style="display: none">front secret</div>',
            'visible<div aria-hidden="true">back secret</div><hr id=answer>',
        )
    )

    assert card.front.text == "visible"
    assert "secret" not in card.front.text + card.back.text
    assert card.back.text == "(empty card)"


def test_conventional_hidden_class_does_not_leak_field_content() -> None:
    card = present_card(
        raw(
            'visible<div class="hidden">front secret</div>',
            '<div class="hidden other">back secret</div><hr id=answer>answer',
        )
    )

    assert card.front.text == "visible"
    assert card.back.text == "answer"
    assert "secret" not in card.front.text + card.back.text


def test_hidden_void_elements_do_not_hide_the_content_after_them() -> None:
    card = present_card(raw('<input hidden value="secret">still visible', "answer"))

    assert card.front.text == "still visible"


def test_duplicate_front_removal_keeps_structural_back_sections_without_marker() -> None:
    card = present_card(
        raw(
            "question",
            "question<h2>Meaning</h2><p>answer</p><h2>Extra</h2><p>detail</p>",
        )
    )

    assert [section.label for section in card.back.sections] == ["Meaning", "Extra"]
    assert card.back.text == "Meaning\nanswer\n\nExtra\ndetail"


def test_exact_raw_front_removal_preserves_unlabelled_prelude_sections_and_audio() -> None:
    front = '<div class="word">大人</div><div>Vocabulary</div>'
    card = present_card(
        RawCardContent(
            IDENTITY,
            front,
            front
            + """
            <br>おとな<br>adult [anki:play:a:0]<br><br>
            <u><span><b>Meaning Mnemonic</b></span></u><br>
            a grown person<br><br>
            <u><span><b>Reading Mnemonic</b></span></u><br>
            おとな sounds like adult
            """,
            back_av=(AVReference("audio", "大人_b.mp3"),),
        )
    )

    assert [section.id for section in card.back.sections] == [
        "back:preamble",
        "back:heading:meaning-mnemonic",
        "back:heading:reading-mnemonic",
    ]
    assert " ".join(card.back.text.split()) == (
        "おとな adult [audio: 大人_b.mp3] "
        "Meaning Mnemonic a grown person "
        "Reading Mnemonic おとな sounds like adult"
    )
    assert "大人 Vocabulary" not in " ".join(card.back.text.split())


def test_colon_terminated_underlined_headings_reconcile_as_label_sections() -> None:
    front = '<div class="word">Adult</div>'
    card = present_card(
        RawCardContent(
            CardTemplateIdentity(305, "Vocabulary", 0, "Recognition"),
            front,
            front
            + """
            <br>Adult<br><br>おとな<br><br>
            <u><span><b>Type:</b></span></u><br>Noun<br><br>
            <u><span><b>Kanji:</b></span></u><br>大, 人 (big, person)<br><br>
            <u><span><b>Meaning Explanation</b></span></u><br>a grown person<br><br>
            <u><span><b>Reading Mnemonic</b></span></u><br>おとな sounds grown-up<br><br>
            <u><span><b>Context Example</b></span></u><br>
            Adults study too. [anki:play:a:0]
            """,
            (
                SourceField("type", "Noun"),
                SourceField("kanji", "大, 人 (big, person)"),
                SourceField("meaning_explanation", "a grown person"),
                SourceField("reading_mnemonic", "おとな sounds grown-up"),
                SourceField("context_example", "Adults study too."),
            ),
            back_av=(AVReference("audio", "大人_b.mp3"),),
        )
    )

    assert [section.id for section in card.back.sections] == [
        "back:preamble",
        "back:label:type",
        "back:label:kanji",
        "back:heading:meaning-explanation",
        "back:heading:reading-mnemonic",
        "back:heading:context-example",
    ]
    assert [section.label for section in card.back.sections] == [
        None,
        "Type",
        "Kanji",
        "Meaning Explanation",
        "Reading Mnemonic",
        "Context Example",
    ]
    assert " ".join(card.back.text.split()) == (
        "Adult おとな Type: Noun Kanji: 大, 人 (big, person) "
        "Meaning Explanation a grown person "
        "Reading Mnemonic おとな sounds grown-up "
        "Context Example Adults study too. [audio: 大人_b.mp3]"
    )


def test_cloze_and_long_prose_are_not_truncated() -> None:
    prose = "A detailed explanation " * 40
    card = present_card(
        raw(
            "The capital is <span class=cloze>[...]</span>.",
            f"<hr id=answer>The capital is <span class=cloze>Paris</span>.<p>{prose}</p>",
        )
    )

    assert "[...]" in card.front.text
    assert "Paris" in card.back.text
    assert prose.strip() in card.back.text


def test_reports_terminal_display_width_without_truncating_unicode() -> None:
    card = present_card(raw("葬a\n👩‍💻", "<hr id=answer>そう"))

    assert card.front.display_width == 3
    assert card.front.text == "葬a\n👩‍💻"


def test_dynamic_template_falls_back_to_a_safe_suggested_field_profile() -> None:
    dictionary_entry = "long dictionary detail " * 80
    card = present_card(
        raw(
            """
            <style>.tooltip { display: none }</style>
            <div class="hidden">漁をする</div>
            <div class="template-help">Need help? Template version 1</div>
            <aside class="tooltip">View the card documentation</aside>
            <img src="_field.css">
            <script>document.querySelector('.hidden').remove()</script>
            <div id="display">漁</div>
            """,
            f"""
            <div class="template-help">Need help? Template version 1</div>
            <aside class="tooltip">View the card documentation</aside>
            <img src="_field.css">
            <div class="hidden">漁</div>
            <div id="reading">りょう</div>
            <ol><li>fishing</li></ol>
            <div id="sentence">漁をする</div>
            <div id="dictionary">{dictionary_entry}</div>
            <img src="answer.png" alt="answer diagram">
            <script>document.querySelector('.template-help').remove()</script>
            """,
            SourceField("Key", "漁"),
            SourceField("Word", "漁"),
            SourceField("Reading", "りょう"),
            SourceField("Definition", "<ol><li>fishing</li></ol>"),
            SourceField("Sentence", "漁をする"),
            SourceField("Dictionary", dictionary_entry),
            SourceField("Picture", '<img src="answer.png" alt="answer diagram">'),
            SourceField("Control", "1"),
            SourceField("Unused secret", "must never leak"),
        )
    )

    assert card.front.text == "漁"
    assert [section.source_label for section in card.back.sections] == [
        "Reading",
        "Definition",
        "Sentence",
        "Dictionary",
        "Picture",
    ]
    assert card.back.text == (
        f"りょう\n\n• fishing\n\n漁をする\n\n{dictionary_entry.strip()}"
        "\n\n[image: answer diagram]"
    )
    assert "Need help" not in card.front.text + card.back.text
    assert "View the card" not in card.front.text + card.back.text
    assert "_field.css" not in card.front.text + card.back.text
    assert "must never leak" not in card.front.text + card.back.text
    assert card.suggested_profile == TemplateFieldProfile(
        prompt_fields=("Key",),
        answer_fields=("Reading", "Definition", "Sentence", "Dictionary", "Picture"),
    )


def test_changed_template_reoffers_setup_when_a_saved_field_disappears() -> None:
    content = raw(
        """
        <div class="template-help">Template controls</div>
        <script>prepareCard()</script>
        <div>question</div>
        """,
        """
        <div class="template-help">Template controls</div>
        <div>question</div><div>answer</div><div>details</div>
        <script>prepareAnswer()</script>
        """,
        SourceField("Prompt", "question"),
        SourceField("Answer", "answer"),
        SourceField("Details", "details"),
    )

    card = present_card(
        content,
        TemplateFieldProfile(
            prompt_fields=("Removed prompt",),
            answer_fields=("Answer", "Details"),
        ),
    )

    assert card.front.text == "question"
    assert card.back.text == "answer\n\ndetails"
    assert card.suggested_profile == TemplateFieldProfile(
        prompt_fields=("Prompt",),
        answer_fields=("Answer", "Details"),
    )


def test_saved_field_profile_controls_prompt_answer_order_and_ignored_fields() -> None:
    content = raw(
        "template question",
        "template question and answer",
        SourceField("Identifier", "internal-id"),
        SourceField("Question", "What survives template changes?"),
        SourceField("Meaning", "Stable fields"),
        SourceField("Example", "A useful example"),
        SourceField("Private note", "must never leak"),
    )

    card = present_card(
        content,
        TemplateFieldProfile(
            prompt_fields=("Question",),
            answer_fields=("Example", "Meaning"),
        ),
    )

    assert card.front.text == "What survives template changes?"
    assert [section.source_label for section in card.back.sections] == [
        "Example",
        "Meaning",
    ]
    assert card.back.text == "A useful example\n\nStable fields"
    assert "internal-id" not in card.front.text + card.back.text
    assert "must never leak" not in card.front.text + card.back.text
    assert card.suggested_profile is None


def test_saved_profile_auto_includes_newly_populated_rendered_fields() -> None:
    content = raw(
        """
        <div class="hidden">internal-id</div><div>question</div>
        <script>prepareCard()</script>
        """,
        """
        <div class="hidden">internal-id</div><div>question</div>
        <div>answer</div><div>new supporting detail</div>
        <script>prepareAnswer()</script>
        """,
        SourceField("Identifier", "internal-id"),
        SourceField("Question", "question"),
        SourceField("Answer", "answer"),
        SourceField("Sometimes populated", "new supporting detail"),
        SourceField("Private note", "must never leak"),
    )

    card = present_card(
        content,
        TemplateFieldProfile(
            prompt_fields=("Question",),
            answer_fields=("Answer",),
        ),
    )

    assert [section.source_label for section in card.back.sections] == [
        "Answer",
        "Sometimes populated",
    ]
    assert "new supporting detail" in card.back.text
    assert "internal-id" not in card.front.text + card.back.text
    assert "must never leak" not in card.front.text + card.back.text

    ignored = present_card(
        content,
        TemplateFieldProfile(
            prompt_fields=("Question",),
            answer_fields=("Answer",),
            ignored_fields=("Sometimes populated",),
        ),
    )
    assert [section.source_label for section in ignored.back.sections] == ["Answer"]
    assert "new supporting detail" not in ignored.back.text
