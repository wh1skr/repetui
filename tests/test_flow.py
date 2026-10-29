import pytest
from rich.console import Console

from repetui.backend import DueCounts, ReviewQueue
from repetui.controls import ReviewAction, ReviewControls
from repetui.flow import (
    SectionState,
    compose_rating_feedback,
    compose_ratings,
    compose_review,
    section_states,
)
from repetui.preferences import AnswerLayout, JsonPreferences, SectionMode
from repetui.presentation import (
    CardTemplateIdentity,
    RawCardContent,
    SourceField,
    TemplateFieldProfile,
    present_card,
)


@pytest.mark.parametrize("delimiter", [".", ")"])
def test_exam_choices_keep_separate_lines_and_annotations(delimiter: str) -> None:
    options = [
        f"A{delimiter} Increase memory",
        f"B{delimiter} Add an internet gateway",
        f"C{delimiter} Use a durable queue for retries and temporary consumer failures",
        f"D{delimiter} Increase concurrency",
    ]
    front = "<div>How should failed work be buffered?</div><p>Choose 1.</p>" + "".join(
        f"<div>{option}</div>" for option in options
    ).replace("durable queue", "<u>durable queue</u>")
    presentation = present_card(RawCardContent(
        CardTemplateIdentity(73, "Exam", 0, "Card"), front, "answer",
    ))
    flow = compose_review(presentation, "Exam", DueCounts(1, 0, 0), 40, revealed=False)

    assert "Choose 1.\n\n" + "\n".join(options) in flow.plain
    assert any(
        flow.plain[span.start:span.end] == "durable queue" and "underline" in str(span.style)
        for span in flow.spans
    )
    lines = [line.plain for line in flow.wrap(Console(width=40), 40)]
    assert all(any(line.startswith(option[:2] + " ") for line in lines) for option in options)


def real_kanji_presentation():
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
    return present_card(
        RawCardContent(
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
    )


def test_flow_keeps_furigana_on_kanji_without_printing_readings() -> None:
    presentation = present_card(
        RawCardContent(
            CardTemplateIdentity(73, "Grammar", 0, "Meaning"),
            "道[みち]へ。",
            "<hr id=answer><ruby>気<rt>き</rt></ruby>をつける。",
        )
    )
    result = compose_review(
        presentation,
        "Japanese",
        DueCounts(0, 0, 1),
        40,
        revealed=True,
        sections=tuple(
            SectionState(section, SectionMode.SHOW)
            for section in presentation.back.sections
        ),
    )

    assert "道へ。" in result.plain
    assert "気をつける。" in result.plain
    assert "みち" not in result.plain
    assert "（き）" not in result.plain
    assert {
        (
            result.plain[span.start : span.end],
            span.style.meta["repetui_furigana"],
        )
        for span in result.spans
        if "repetui_furigana" in getattr(span.style, "meta", {})
    } == {("道", "みち"), ("気", "き")}


def test_flow_can_show_furigana_inline_without_leaking_hidden_answer() -> None:
    presentation = present_card(
        RawCardContent(
            CardTemplateIdentity(73, "Grammar", 0, "Meaning"),
            "道[みち]へ。",
            "<hr id=answer><u><ruby>気<rt>き</rt></ruby></u>をつける。",
        )
    )
    front = compose_review(
        presentation,
        "Japanese",
        DueCounts(0, 0, 1),
        40,
        revealed=False,
        show_readings=True,
    )
    assert "道[みち]へ。" in front.plain
    assert "気[き]" not in front.plain

    answer = compose_review(
        presentation,
        "Japanese",
        DueCounts(0, 0, 1),
        40,
        revealed=True,
        sections=tuple(
            SectionState(section, SectionMode.SHOW)
            for section in presentation.back.sections
        ),
        show_readings=True,
    )
    assert "道[みち]へ。" in answer.plain
    assert "気[き]をつける。" in answer.plain
    assert "道[みち][みち]" not in answer.plain
    assert "気[き][き]" not in answer.plain
    assert {
        answer.plain[span.start : span.end]
        for span in answer.spans
        if "underline" in str(span.style)
    } == {"気"}


def test_image_marks_follow_reveal_and_fold_visibility_in_review_flow() -> None:
    presentation = present_card(RawCardContent(
        CardTemplateIdentity(73, "Pictures", 0, "Card"),
        'Which one? <img src="front.png">',
        '<hr id=answer><h2>Picture</h2><img src="back.png">',
    ))

    def sources(revealed: bool, mode: SectionMode, expanded: bool = False) -> list[str]:
        flow = compose_review(
            presentation, "Pictures", DueCounts(1, 0, 0), 40,
            revealed=revealed,
            sections=tuple(SectionState(section, mode, expanded=expanded)
                           for section in presentation.back.sections),
        )
        return [
            span.style.meta["repetui_image"] for span in flow.spans
            if "repetui_image" in getattr(span.style, "meta", {})
        ]

    assert sources(False, SectionMode.SHOW) == ["front.png"]
    assert sources(True, SectionMode.FOLD) == ["front.png"]
    assert sources(True, SectionMode.FOLD, expanded=True) == ["front.png", "back.png"]
    assert sources(True, SectionMode.SHOW) == ["front.png", "back.png"]
    assert sources(True, SectionMode.HIDE) == ["front.png"]


@pytest.mark.parametrize("separator", ["<br>", "</p><p>"])
def test_front_readings_survive_multiline_compaction(separator) -> None:
    presentation = present_card(RawCardContent(
        CardTemplateIdentity(1, "Basic", 0, "Card"),
        f"<p><u>道[みち]</u>{separator}気[き]</p>", "answer",
    ))
    result = compose_review(
        presentation, "Japanese", DueCounts(0, 0, 1), 40,
        revealed=False, show_readings=True,
    )
    assert "道[みち]" in result.plain
    assert "気[き]" in result.plain
    assert "道" in {
        result.plain[span.start:span.end] for span in result.spans
        if "underline" in str(span.style)
    }


def test_short_answer_blocks_keep_readings_and_underlines() -> None:
    presentation = present_card(RawCardContent(
        CardTemplateIdentity(1, "Basic", 0, "Card"), "Q",
        "<hr id=answer><p><u>道[みち]</u></p><p>気[き]</p>",
    ))
    result = compose_review(
        presentation, "Japanese", DueCounts(0, 0, 1), 40, revealed=True,
        sections=tuple(SectionState(s, SectionMode.SHOW) for s in presentation.back.sections),
        show_readings=True,
    )
    assert "道[みち]\n気[き]" in result.plain
    assert "道" in {
        result.plain[span.start:span.end] for span in result.spans
        if "underline" in str(span.style)
    }


def test_readings_are_measured_before_placing_due_counts() -> None:
    presentation = present_card(RawCardContent(
        CardTemplateIdentity(1, "Basic", 0, "Card"), "道[みち]へ。", "answer",
    ))
    result = compose_review(
        presentation, "Japanese", DueCounts(0, 0, 1), 40,
        revealed=False, show_readings=True,
    )
    assert "0/0/1" in result.wrap(Console(width=40), 40)[0].plain


def test_real_kanji_card_becomes_compact_flow_without_control_noise() -> None:
    presentation = real_kanji_presentation()
    states = tuple(
        SectionState(section, SectionMode.SHOW)
        for section in presentation.back.sections
    )

    front = compose_review(
        presentation,
        "完全な統計::日本語",
        DueCounts(8, 17, 213),
        40,
        revealed=False,
    ).plain
    revealed = compose_review(
        presentation,
        "完全な統計::日本語",
        DueCounts(8, 17, 213),
        40,
        revealed=True,
        sections=states,
    ).plain

    assert front == "粋 · Kanji Meaning          238 8/17/213"
    assert "[type answer]" not in front
    assert "Recognition" not in front
    assert "\n" not in front
    assert revealed.splitlines()[1] == (
        "Meaning: Stylish  ·  On'yomi: すい  ·  Kun'yomi: いき  ·  "
        "Radicals: 米, 九, 十 (rice, nine, cross)"
    )
    assert "cross)\nMeaning Mnemonic · mnemonic paragraph" in revealed
    assert "meaning info\nReading Mnemonic · reading paragraph" in revealed
    assert "reading info" in revealed


def test_stacked_flow_starts_each_short_answer_at_the_left_edge() -> None:
    presentation = real_kanji_presentation()
    states = tuple(
        SectionState(section, SectionMode.SHOW)
        for section in presentation.back.sections
    )

    revealed = compose_review(
        presentation,
        "Japanese",
        DueCounts(8, 17, 213),
        40,
        revealed=True,
        sections=states,
        answer_layout=AnswerLayout.STACKED,
    )

    assert revealed.plain.splitlines()[1:5] == [
        "Stylish  · Meaning",
        "すい  · On'yomi",
        "いき  · Kun'yomi",
        "米, 九, 十 (rice, nine, cross)  · Radicals",
    ]
    styled_fragments = {
        (revealed.plain[span.start : span.end], str(span.style))
        for span in revealed.spans
    }
    assert ("Meaning", "#817d76") in styled_fragments
    assert ("On'yomi", "#817d76") in styled_fragments
    assert "mnemonic paragraph" in revealed.plain
    assert "meaning info" in revealed.plain


def test_stacked_flow_keeps_a_generic_one_line_answer_unlabelled() -> None:
    presentation = present_card(
        RawCardContent(
            CardTemplateIdentity(1, "Basic", 0, "Card 1"),
            "question",
            "answer",
        )
    )
    states = tuple(
        SectionState(section, SectionMode.SHOW)
        for section in presentation.back.sections
    )

    revealed = compose_review(
        presentation,
        "Default",
        DueCounts(1, 0, 0),
        40,
        revealed=True,
        sections=states,
        answer_layout=AnswerLayout.STACKED,
    )

    assert revealed.plain.splitlines()[1:] == ["answer"]


@pytest.mark.parametrize("answer_layout", tuple(AnswerLayout))
def test_short_unlabelled_answers_use_adjacent_rows_in_every_layout(
    answer_layout: AnswerLayout,
) -> None:
    front = '<div class="word">房</div><div>Vocabulary Meaning</div>'
    presentation = present_card(
        RawCardContent(
            CardTemplateIdentity(204, "Japanese Vocabulary", 0, "Vocabulary Meaning"),
            front,
            front + "<br>Cluster, Tassel, Tuft<br><br>ふさ",
        )
    )
    states = tuple(
        SectionState(section, SectionMode.SHOW)
        for section in presentation.back.sections
    )

    revealed = compose_review(
        presentation,
        "Japanese::Vocabulary",
        DueCounts(1, 0, 37),
        40,
        revealed=True,
        sections=states,
        answer_layout=answer_layout,
    )

    assert revealed.plain.splitlines()[1:] == ["Cluster, Tassel, Tuft", "ふさ"]


@pytest.mark.parametrize("answer_layout", tuple(AnswerLayout))
def test_unlabelled_long_prose_keeps_its_paragraph_gap(
    answer_layout: AnswerLayout,
) -> None:
    front = "Question"
    first_paragraph = (
        "This explanation is intentionally longer than a short answer value so its "
        "paragraph structure must remain visible."
    )
    second_paragraph = "This supporting explanation belongs in a separate paragraph."
    presentation = present_card(
        RawCardContent(
            CardTemplateIdentity(204, "Japanese", 0, "Recognition"),
            front,
            front + f"<br>{first_paragraph}<br><br>{second_paragraph}",
        )
    )
    states = tuple(
        SectionState(section, SectionMode.SHOW)
        for section in presentation.back.sections
    )

    revealed = compose_review(
        presentation,
        "Japanese",
        DueCounts(1, 0, 0),
        40,
        revealed=True,
        sections=states,
        answer_layout=answer_layout,
    )

    assert f"{first_paragraph}\n\n{second_paragraph}" in revealed.plain


def test_stacked_flow_leaves_multiline_and_folded_sections_unchanged() -> None:
    presentation = real_kanji_presentation()
    states = (
        SectionState(presentation.back.sections[4], SectionMode.SHOW),
        SectionState(
            presentation.back.sections[5],
            SectionMode.FOLD,
            selected=True,
        ),
    )

    compact = compose_review(
        presentation,
        "Japanese",
        DueCounts(8, 17, 213),
        40,
        revealed=True,
        sections=states,
    ).plain
    stacked = compose_review(
        presentation,
        "Japanese",
        DueCounts(8, 17, 213),
        40,
        revealed=True,
        sections=states,
        answer_layout=AnswerLayout.STACKED,
    ).plain

    assert stacked == compact
    assert "mnemonic paragraph\n\nmeaning info" in stacked
    assert "› Reading Mnemonic" in stacked


def test_review_count_cluster_keeps_neutral_total_and_anki_split_colours() -> None:
    result = compose_review(
        real_kanji_presentation(),
        "Japanese",
        DueCounts(9, 5, 114),
        40,
        revealed=False,
    )
    styled_fragments = {
        (result.plain[span.start : span.end], span.style) for span in result.spans
    }

    assert result.plain.endswith("128 9/5/114")
    assert ("128", "#aaa49b") in styled_fragments
    assert ("9", "#68a8df") in styled_fragments
    assert ("5", "#dc6b72") in styled_fragments
    assert ("114", "#79c98b") in styled_fragments


@pytest.mark.parametrize(
    ("queue", "underlined_count"),
    [
        (ReviewQueue.NEW, "9"),
        (ReviewQueue.LEARNING, "5"),
        (ReviewQueue.REVIEW, "114"),
    ],
)
def test_current_queue_underlines_only_its_count(
    queue: ReviewQueue, underlined_count: str
) -> None:
    result = compose_review(
        real_kanji_presentation(),
        "Japanese",
        DueCounts(9, 5, 114),
        40,
        revealed=False,
        current_queue=queue,
    )
    underlined = [
        result.plain[span.start : span.end]
        for span in result.spans
        if "underline" in str(span.style)
    ]

    assert underlined == [underlined_count]


def test_formatted_answer_keeps_inline_underline_without_template_filler() -> None:
    presentation = present_card(
        RawCardContent(
            CardTemplateIdentity(73, "Grammar", 0, "Meaning"),
            "<div>荷物が多すぎて、バッグに入りそうもない。</div>"
            "<p>What is happening?</p><p>Readings on hover or tap.</p>",
            "<div>荷物が多すぎて、バッグに入り<u>そうもない</u>。</div>"
            "<p>It is <u>very unlikely</u> to fit.</p>",
            (
                SourceField("Sentence", "荷物が多すぎて、バッグに入りそうもない。"),
                SourceField("Question", "What is happening?"),
                SourceField("Answer", "荷物が多すぎて、バッグに入り<u>そうもない</u>。"),
                SourceField("Translation", "It is <u>very unlikely</u> to fit."),
            ),
        ),
        TemplateFieldProfile(
            ("Sentence",),
            ("Answer", "Translation"),
            ("Question",),
        ),
    )
    result = compose_review(
        presentation,
        "Grammar",
        DueCounts(1, 0, 0),
        40,
        revealed=True,
        sections=tuple(
            SectionState(section, SectionMode.SHOW)
            for section in presentation.back.sections
        ),
    )

    underlined = {
        result.plain[span.start : span.end]
        for span in result.spans
        if "underline" in str(span.style)
    }
    assert {"そうもない", "very unlikely"} <= underlined
    assert "What is happening?" not in result.plain
    assert "Readings on hover or tap." not in result.plain


def test_grammar_css_class_underlines_only_the_emphasized_phrases() -> None:
    presentation = present_card(
        RawCardContent(
            CardTemplateIdentity(73, "Grammar", 0, "Meaning"),
            "荷物が多すぎて、バッグに入りそうもない。",
            "荷物が多すぎて、バッグに入りそうもない。 It is very unlikely to fit.",
            (
                SourceField("Sentence", "荷物が多すぎて、バッグに入りそうもない。"),
                SourceField(
                    "Answer",
                    '荷物が多すぎて、バッグに入り<span class="grammar-phrase">'
                    "そうもない</span>。",
                ),
                SourceField(
                    "Translation",
                    'It is <span class="grammar-meaning">very unlikely</span> to fit.',
                ),
            ),
            card_css=(
                ".grammar-phrase,.grammar-meaning {"
                "text-decoration: underline; text-decoration-color: #aaa787}"
            ),
        ),
        TemplateFieldProfile(("Sentence",), ("Answer", "Translation")),
    )
    result = compose_review(
        presentation,
        "Grammar",
        DueCounts(1, 0, 0),
        40,
        revealed=True,
        sections=tuple(
            SectionState(section, SectionMode.SHOW)
            for section in presentation.back.sections
        ),
    )

    underlined = {
        result.plain[span.start : span.end]
        for span in result.spans
        if "underline" in str(span.style)
    }
    assert underlined == {"そうもない", "very unlikely"}


def test_prompt_field_underline_survives_compact_header() -> None:
    presentation = present_card(
        RawCardContent(
            CardTemplateIdentity(1, "Basic", 0, "Card 1"),
            "<u>important</u> prompt",
            "answer",
            (
                SourceField("Prompt", "<u>important</u> prompt"),
                SourceField("Answer", "answer"),
            ),
        ),
        TemplateFieldProfile(("Prompt",), ("Answer",)),
    )

    result = compose_review(
        presentation,
        "Deck",
        DueCounts(1, 0, 0),
        40,
        revealed=False,
    )

    assert [
        result.plain[span.start : span.end]
        for span in result.spans
        if "underline" in str(span.style)
    ] == ["important"]


def test_prompt_underline_does_not_style_matching_due_count() -> None:
    presentation = present_card(
        RawCardContent(
            CardTemplateIdentity(1, "Basic", 0, "Card 1"),
            "<u>1</u>",
            "answer",
            (SourceField("Prompt", "<u>1</u>"), SourceField("Answer", "answer")),
        ),
        TemplateFieldProfile(("Prompt",), ("Answer",)),
    )

    result = compose_review(
        presentation, "Deck", DueCounts(1, 0, 0), 40, revealed=False
    )

    assert [
        (span.start, result.plain[span.start : span.end])
        for span in result.spans
        if "underline" in str(span.style)
    ] == [(0, "1")]


def test_expanded_inline_label_does_not_repeat_its_heading() -> None:
    presentation = real_kanji_presentation()
    meaning = presentation.back.sections[0]

    revealed = compose_review(
        presentation,
        "Japanese",
        DueCounts(1, 0, 0),
        40,
        revealed=True,
        sections=(
            SectionState(
                meaning,
                SectionMode.FOLD,
                expanded=True,
                selected=True,
            ),
        ),
    ).plain

    assert "▾ Meaning\nStylish" in revealed
    assert "▾ Meaning\nMeaning:" not in revealed


def test_rating_row_uses_current_bindings_and_marks_unbound_actions() -> None:
    controls = ReviewControls.defaults().with_binding(
        ReviewAction.AGAIN, "2", replace=True
    )

    result = compose_ratings(40, controls)

    assert result.plain == "2 again  - hard  3 good  4 easy"


@pytest.mark.parametrize(
    ("rating", "label", "colour"),
    (
        (1, "again", "#dc6b72"),
        (2, "hard", "#d7b85a"),
        (3, "good", "#79c98b"),
        (4, "easy", "#68a8df"),
    ),
)
def test_rating_feedback_identifies_the_accepted_anki_action(
    rating: int, label: str, colour: str
) -> None:
    result = compose_rating_feedback(rating)

    assert result.plain == f"rated · {rating} {label}"
    assert any(str(span.style) == f"bold {colour}" for span in result.spans)


def test_review_and_preview_share_fold_selection_without_temporary_expansion(tmp_path):
    presentation = present_card(RawCardContent(
        CardTemplateIdentity(1, "Basic", 0, "Card"), "question",
        '<hr id=answer><h2>First</h2>one<h2>Second</h2>two<h2>Hidden</h2>three',
    ))
    first, second, hidden = presentation.back.sections
    preferences = JsonPreferences(tmp_path / "preferences.json")
    for section in (first, second):
        preferences.set_mode(presentation.identity, section.id, SectionMode.FOLD)
    preferences.set_mode(presentation.identity, hidden.id, SectionMode.HIDE)
    review = section_states(presentation, preferences, 3, {second.id})
    preview = section_states(presentation, preferences, 3)
    assert [state.section.id for state in review if state.selected] == [second.id]
    assert [state.section.id for state in preview if state.selected] == [second.id]
    assert review[1].expanded and not any(state.expanded for state in preview)
    assert review[2].mode is SectionMode.HIDE and not review[2].selected
    for section in (first, second):
        preferences.set_mode(presentation.identity, section.id, SectionMode.SHOW)
    assert not any(state.selected for state in section_states(presentation, preferences, 3))
