import pytest

from repetui.controls import BindingConflict, ReviewAction, ReviewControls


def test_review_controls_start_with_terminal_defaults() -> None:
    controls = ReviewControls.defaults()

    assert controls.binding(ReviewAction.REVEAL_GOOD) == "enter"
    assert controls.binding(ReviewAction.AGAIN) == "1"
    assert controls.binding(ReviewAction.HARD) == "2"
    assert controls.binding(ReviewAction.GOOD) == "3"
    assert controls.binding(ReviewAction.EASY) == "4"
    assert controls.binding(ReviewAction.UNDO) == "u"
    assert controls.binding(ReviewAction.BURY) == "b"
    assert controls.binding(ReviewAction.SUSPEND) == "x"
    assert controls.binding(ReviewAction.FLAG) == "f"
    assert controls.binding(ReviewAction.READINGS) == "r"
    assert controls.binding(ReviewAction.REPLAY_AUDIO) == "p"
    assert controls.binding(ReviewAction.VIEW_IMAGE) == "v"
    assert controls.binding(ReviewAction.COPY_CARD) == "y"
    assert controls.binding(ReviewAction.AUDIO_PRACTICE) == "a"
    assert controls.binding(ReviewAction.SYNC) == "s"


def test_existing_r_binding_is_preserved_when_readings_action_is_added() -> None:
    controls = ReviewControls.from_saved({"again": "r", "sync": "s"})

    assert controls.binding(ReviewAction.AGAIN) == "r"
    assert controls.binding(ReviewAction.READINGS) is None


def test_existing_p_binding_is_preserved_when_replay_action_is_added() -> None:
    controls = ReviewControls.from_saved({"again": "p"})

    assert controls.binding(ReviewAction.AGAIN) == "p"
    assert controls.binding(ReviewAction.REPLAY_AUDIO) is None


def test_existing_v_binding_is_preserved_when_view_action_is_added() -> None:
    controls = ReviewControls.from_saved({"again": "v"})

    assert controls.binding(ReviewAction.AGAIN) == "v"
    assert controls.binding(ReviewAction.VIEW_IMAGE) is None


def test_existing_y_binding_is_preserved_when_copy_action_is_added() -> None:
    controls = ReviewControls.from_saved({"again": "y"})
    assert controls.binding(ReviewAction.AGAIN) == "y"
    assert controls.binding(ReviewAction.COPY_CARD) is None


def test_existing_a_binding_is_preserved_when_audio_practice_is_added() -> None:
    controls = ReviewControls.from_saved({"again": "a"})
    assert controls.binding(ReviewAction.AGAIN) == "a"
    assert controls.binding(ReviewAction.AUDIO_PRACTICE) is None


def test_binding_conflict_requires_confirmation_and_unbinds_displaced_action() -> None:
    controls = ReviewControls.defaults()

    with pytest.raises(BindingConflict) as conflict:
        controls.with_binding(ReviewAction.UNDO, "b")

    assert conflict.value.action is ReviewAction.BURY
    assert controls.binding(ReviewAction.UNDO) == "u"
    assert controls.binding(ReviewAction.BURY) == "b"

    replaced = controls.with_binding(ReviewAction.UNDO, "b", replace=True)

    assert replaced.binding(ReviewAction.UNDO) == "b"
    assert replaced.binding(ReviewAction.BURY) is None


def test_selected_action_can_restore_its_default_binding() -> None:
    customized = ReviewControls.defaults().with_binding(ReviewAction.UNDO, "z")

    restored = customized.with_default(ReviewAction.UNDO)

    assert restored.binding(ReviewAction.UNDO) == "u"
