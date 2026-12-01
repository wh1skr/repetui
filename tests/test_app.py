import asyncio
from collections.abc import Callable
from pathlib import Path
from threading import Event

import pytest
from PIL import Image, ImageDraw
from textual.containers import ScrollableContainer, VerticalScroll
from textual.widgets import Input, ListItem, Static
from textual.widgets._toast import Toast

import repetui.app as app_module
from repetui import __version__
from repetui.addons import (
    AddOnDefinition,
    AddOnEvent,
    AddOnEventType,
    ChoiceSetting,
    NumberSetting,
    PresentationCue,
    PresentationCueType,
    ToggleSetting,
)
from repetui.app import (
    CompletionCelebrationScreen,
    DeckItem,
    DeckScreen,
    ErrorScreen,
    FlagSelectionPill,
    ImageDetailScreen,
    MediaProgressScreen,
    MediaUpdated,
    NotificationDetailScreen,
    OperationStatusPill,
    RepetuiApp,
    ReviewScreen,
    SettingsScreen,
    StartupRecoveryScreen,
    SyncPopup,
    TemplateFieldSetupScreen,
    TemplateFieldsSettingItem,
    compose_deck_row,
)
from repetui.backend import BackendError, CollectionInUseError, Deck, DueCounts, ReviewCard
from repetui.config import ProfilePaths
from repetui.controls import ReviewAction, ReviewControls
from repetui.deck_tree import VisibleDeckRow
from repetui.media_sync import MediaSyncSnapshot, MediaSyncStatus
from repetui.native_images import NativeImageOverlay
from repetui.preferences import (
    ActionFeedbackDuration,
    AnswerLayout,
    JsonPreferences,
    SectionMode,
)
from repetui.presentation import (
    AVReference,
    CardTemplateIdentity,
    RawCardContent,
    SourceField,
    TemplateFieldProfile,
    present_card,
)
from repetui.recovery import CollectionOwner
from repetui.sync import FullSyncDirection, SyncOutcome, SyncStatus


class FakeBackend:
    def __init__(
        self,
        card_content: RawCardContent | None = None,
        decks: list[Deck] | None = None,
        counts: DueCounts | None = None,
    ) -> None:
        self.is_open = False
        self.rating = None
        self.card_available = True
        self.card_content = card_content
        self._decks = decks or [Deck(1, "Japanese", 0, DueCounts(2, 1, 7))]
        self._counts = counts or DueCounts(2, 1, 7)
        self.begun_deck_ids: list[int] = []
        self.count_calls = 0
        self.undo_calls = 0
        self.undo_available = True
        self.operations: list[str] = []
        self.flags: list[int] = []
        self.fail_operation: str | None = None
        self.fail_refresh_after_operation = False
        self.sample_contents: tuple[RawCardContent, ...] = ()

    def open(self) -> None:
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def media_sync_task(self, profile, report, *, endpoint=None):
        return None

    def decks(self) -> list[Deck]:
        return self._decks

    def begin_review(self, deck_id: int) -> None:
        assert any(deck.id == deck_id for deck in self._decks)
        self.begun_deck_ids.append(deck_id)

    def counts(self) -> DueCounts:
        self.count_calls += 1
        if self.fail_refresh_after_operation and (
            self.undo_calls or self.operations or self.flags
        ):
            raise BackendError("private refresh detail")
        return self._counts if self.card_available else DueCounts(0, 0, 0)

    def next_card(self) -> ReviewCard | None:
        if self.card_available:
            content = self.card_content
            if content is None:
                identity = CardTemplateIdentity(1, "Basic", 0, "Card 1")
                content = RawCardContent(identity, "question", "answer")
            presentation = present_card(content)
            return ReviewCard(42, presentation, raw_content=content)
        return None

    def media_path(self, filename: str) -> Path:
        return Path("/tmp/collection.media") / filename

    def sample_cards(
        self,
        identity: CardTemplateIdentity,
        *,
        exclude_card_id: int,
        limit: int = 4,
    ) -> tuple[RawCardContent, ...]:
        return self.sample_contents[:limit]

    def answer(self, rating: int) -> None:
        self.rating = rating
        self.card_available = False

    def undo(self) -> bool:
        self.undo_calls += 1
        if self.fail_operation == "undo":
            raise BackendError("private undo detail")
        if not self.undo_available:
            return False
        self.card_available = True
        return True

    def bury_current(self) -> None:
        if self.fail_operation == "bury":
            raise BackendError("private bury detail")
        self.operations.append("bury")
        self.card_available = False

    def suspend_current(self) -> None:
        if self.fail_operation == "suspend":
            raise BackendError("private suspend detail")
        self.operations.append("suspend")
        self.card_available = False

    def set_current_flag(self, flag: int) -> None:
        if self.fail_operation == "flag":
            raise BackendError("private flag detail")
        self.flags.append(flag)


def make_app(
    tmp_path: Path | None = None,
    card_content: RawCardContent | None = None,
    preferences: JsonPreferences | None = None,
    decks: list[Deck] | None = None,
    counts: DueCounts | None = None,
    syncer: Callable[[ProfilePaths], SyncOutcome] | None = None,
    add_ons: tuple[AddOnDefinition, ...] | None = None,
    full_syncer: Callable[[ProfilePaths, FullSyncDirection], SyncOutcome] | None = None,
) -> tuple[RepetuiApp, FakeBackend]:
    backend = FakeBackend(card_content, decks, counts)
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    store = preferences or JsonPreferences(
        (tmp_path or Path("/tmp")) / "preferences.json"
    )
    options = {"add_ons": add_ons}
    if syncer is not None:
        options["syncer"] = syncer
    if full_syncer is not None:
        options["full_syncer"] = full_syncer
    app = RepetuiApp(backend, profile, store, **options)
    return app, backend


class TwoCardBackend(FakeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.card_ids = [42, 43]

    def counts(self) -> DueCounts:
        self.count_calls += 1
        return DueCounts(0, 0, len(self.card_ids))

    def next_card(self) -> ReviewCard | None:
        if not self.card_ids:
            return None
        identity = CardTemplateIdentity(1, "Basic", 0, "Card 1")
        content = RawCardContent(
            identity,
            f"question {self.card_ids[0]}",
            f"answer {self.card_ids[0]}",
        )
        return ReviewCard(self.card_ids[0], present_card(content))

    def answer(self, rating: int) -> None:
        self.rating = rating
        self.card_ids.pop(0)

    def bury_current(self) -> None:
        self.operations.append("bury")
        self.card_ids.pop(0)

    def suspend_current(self) -> None:
        self.operations.append("suspend")
        self.card_ids.pop(0)


def rendered_text(screen: ReviewScreen) -> str:
    return str(screen.query_one("#card").render())


def rendered_card_row(screen: ReviewScreen, row: int) -> str:
    return screen.query_one("#card").render_line(row).text.rstrip()


def japanese_card() -> RawCardContent:
    return RawCardContent(
        CardTemplateIdentity(204, "Japanese", 0, "Recognition"),
        "葬",
        """<hr id=answer>
        <h2>Reading</h2><p>そう</p>
        <h2>Meaning</h2><p>burial; interment</p>
        <h2>Mnemonic</h2><p>Flowers laid upon a grave.</p>
        <h2>Examples</h2><p>葬式 — funeral</p>
        """,
    )


def dynamic_card() -> RawCardContent:
    return RawCardContent(
        CardTemplateIdentity(900, "Dynamic", 0, "Card 1"),
        """
        <div class="hidden">internal-id</div>
        <div>template controls</div>
        <div>actual question</div>
        <script>prepareCard()</script>
        """,
        """
        <div class="hidden">internal-id</div>
        <div>template controls</div>
        <div>actual question</div><div>actual answer</div>
        <script>prepareAnswer()</script>
        """,
        (
            SourceField("Identifier", "internal-id"),
            SourceField("Question", "actual question"),
            SourceField("Answer", "actual answer"),
        ),
    )


@pytest.mark.asyncio
async def test_review_uses_the_saved_field_profile_for_a_dynamic_template(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    preferences.set_field_profile(
        content.identity,
        TemplateFieldProfile(("Question",), ("Answer",)),
    )
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")

        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert "actual question" in rendered_text(review)
        assert "internal-id" not in rendered_text(review)

        await pilot.press("enter")

        assert "actual answer" in rendered_text(review)
        assert "template controls" not in rendered_text(review)


@pytest.mark.asyncio
async def test_inline_picture_keeps_prompt_and_rating_visible_at_40x6(tmp_path) -> None:
    image = Image.new("RGB", (32, 24), "white")
    ImageDraw.Draw(image).rectangle((4, 3, 27, 20), fill="red")
    image.save(tmp_path / "front.png")
    image.save(tmp_path / "back.png")
    content = RawCardContent(
        CardTemplateIdentity(1, "Pictures", 0, "Card"),
        'Question <img src="front.png"> after image',
        '<hr id=answer>Answer <img src="back.png">',
    )
    app, backend = make_app(tmp_path, content)
    backend.media_path = lambda name: tmp_path / name

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        await pilot.pause()
        front = rendered_text(review)
        assert front.count("Question") == 1
        assert front.count("after image") == 1
        assert "[image: front.png]" in front
        assert "[image: back.png]" not in front
        assert "[picture unavailable]" not in front
        assert "[image:" not in rendered_card_row(review, 0)
        assert review.query_one("#card-scroll", VerticalScroll).region.height >= 3

        await pilot.press("enter")
        await pilot.pause()
        assert "[image: back.png]" in rendered_text(review)
        assert review.revealed
        assert review.query_one("#review-actions", Static).display


@pytest.mark.asyncio
async def test_image_only_card_with_multiple_pictures_scrolls_at_40x6(tmp_path) -> None:
    image = Image.new("RGB", (24, 24), "#266d9d")
    for name in ("one.png", "two.png", "three.png"):
        image.save(tmp_path / name)
    content = RawCardContent(
        CardTemplateIdentity(1, "Pictures", 0, "Card"),
        '<img src="one.png"><img src="two.png"><img src="three.png">',
        '<hr id=answer>Done',
    )
    app, backend = make_app(tmp_path, content)
    backend.media_path = lambda name: tmp_path / name

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        await pilot.pause()
        card = rendered_text(review)
        assert card.index("[image: one.png]") < card.index("[image: two.png]")
        assert card.index("[image: two.png]") < card.index("[image: three.png]")
        assert "[picture unavailable]" not in card
        assert "[image:" not in rendered_card_row(review, 0)
        scroller = review.query_one("#card-scroll", VerticalScroll)
        await pilot.press("G")
        await pilot.pause()
        assert scroller.scroll_y > 0


@pytest.mark.asyncio
async def test_image_detail_selects_visible_pictures_pans_and_returns_at_40x6(
    tmp_path, monkeypatch
) -> None:
    sound_plays = []

    class FakeAudioPlayer:
        def __init__(self, report_error) -> None:
            self.report_error = report_error

        def play(self, paths) -> None:
            sound_plays.append(tuple(paths))

        def stop(self) -> None:
            pass

        async def close(self) -> None:
            pass

    monkeypatch.setattr(app_module, "CardAudioPlayer", FakeAudioPlayer)
    image = Image.new("RGB", (640, 480), "#c3dae5")
    drawing = ImageDraw.Draw(image)
    for x in range(0, 640, 32):
        drawing.line((x, 0, x, 479), fill="#b73524", width=5)
    for y in range(0, 480, 32):
        drawing.line((0, y, 639, y), fill="#2a694b", width=5)
    for name in ("front-one.png", "front-two.png", "answer.png"):
        image.save(tmp_path / name)
    content = RawCardContent(
        CardTemplateIdentity(1, "Pictures", 0, "Card"),
        '<img src="front-one.png"><img src="front-two.png">',
        '<hr id=answer><h2>Answer picture</h2><img src="answer.png">',
        front_av=(AVReference("audio", "front.wav"),),
    )
    presentation = present_card(content)
    answer_section = next(
        section for section in presentation.back.sections if section.images
    )
    preferences = JsonPreferences(tmp_path / "preferences.json")
    preferences.set_mode(content.identity, answer_section.id, SectionMode.FOLD)
    app, backend = make_app(tmp_path, content, preferences)
    backend.media_path = lambda name: tmp_path / name

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        card = review.card
        assert card is not None
        assert len(sound_plays) == 1

        await pilot.press("v")
        viewer = app.screen
        assert isinstance(viewer, ImageDetailScreen)
        assert viewer.sources == ("front-one.png", "front-two.png")
        scroller = viewer.query_one("#image-detail-scroll", ScrollableContainer)
        picture = viewer.query_one("#image-detail-picture", Static)
        assert scroller.region.height >= 4
        assert len(str(picture.render()).splitlines()) > 3
        await pilot.press("right", "down")
        assert scroller.scroll_x > 0 and scroller.scroll_y > 0
        await pilot.press("tab")
        assert viewer.index == 1
        await pilot.press("shift+tab")
        assert viewer.index == 0
        await pilot.resize_terminal(55, 10)
        assert isinstance(app.screen, ImageDetailScreen)
        assert viewer.index == 0
        await pilot.press("space", "3", "escape")
        assert app.screen is review
        assert review.card is card and review.revealed is False
        assert backend.rating is None and len(sound_plays) == 1

        await pilot.press("enter", "v")
        sound_plays_after_reveal = len(sound_plays)
        viewer = app.screen
        assert isinstance(viewer, ImageDetailScreen)
        assert viewer.sources == ("front-one.png", "front-two.png")
        await pilot.press("escape", "space", "v")
        viewer = app.screen
        assert isinstance(viewer, ImageDetailScreen)
        assert viewer.sources == ("front-one.png", "front-two.png", "answer.png")
        await pilot.press("tab", "tab")
        assert viewer.index == 2
        assert "3/3" in str(viewer.query_one("#image-detail-header", Static).render())
        await pilot.press("escape")
        assert app.screen is review and review.revealed is True
        assert review.card is card and backend.rating is None
        assert len(sound_plays) == sound_plays_after_reveal
        await pilot.press("3")
        assert backend.rating == 3


@pytest.mark.asyncio
async def test_native_preview_and_detail_clear_on_review_transitions_at_40x6(tmp_path) -> None:
    Image.new("RGB", (32, 24), "#b73524").save(tmp_path / "front.png")
    Image.new("RGB", (32, 24), "#2a694b").save(tmp_path / "back.png")
    content = RawCardContent(
        CardTemplateIdentity(1, "Pictures", 0, "Card"),
        '<img src="front.png">',
        '<hr id=answer><img src="back.png">',
    )
    app, backend = make_app(tmp_path, content)
    backend.media_path = lambda name: tmp_path / name
    emitted: list[str] = []

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        review._native = NativeImageOverlay(emitted.append, enabled=True)
        review._native_invalidated()
        await pilot.pause()
        assert any("a=p,i=" in part for part in emitted)

        emitted.clear()
        await pilot.press("enter")  # Reveal replaces the preview placements.
        await pilot.pause()
        assert any("a=d,d=I,i=" in part for part in emitted)
        assert any("a=p,i=" in part for part in emitted)

        emitted.clear()
        await pilot.press("v")
        viewer = app.screen
        assert isinstance(viewer, ImageDetailScreen)
        assert any("a=d,d=I,i=" in part for part in emitted)
        viewer._native = NativeImageOverlay(emitted.append, enabled=True)
        viewer._native_invalidated()
        await pilot.pause()
        assert any("a=p,i=" in part for part in emitted)

        emitted.clear()
        await pilot.press("down", "right")
        await pilot.pause()
        assert any("a=d,d=I,i=" in part for part in emitted)
        assert any("a=p,i=" in part for part in emitted)

        emitted.clear()
        await pilot.resize_terminal(55, 10)
        await pilot.pause()
        assert any("a=d,d=I,i=" in part for part in emitted)
        assert any("a=p,i=" in part for part in emitted)

        emitted.clear()
        await pilot.press("escape")
        await pilot.pause()
        assert any("a=d,d=I,i=" in part for part in emitted)
        assert app.screen is review
        await pilot.press("3")
        await pilot.pause()
        assert backend.rating == 3
        assert review._native_pictures == ()


@pytest.mark.asyncio
async def test_view_picture_key_without_visible_image_keeps_review_state(tmp_path) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "v")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is not None and review.revealed is False
        assert backend.rating is None


@pytest.mark.asyncio
async def test_recorded_audio_follows_visible_side_and_replay_at_40x6(
    tmp_path, monkeypatch
) -> None:
    events: list[tuple[str, tuple[str, ...]]] = []

    class FakeAudioPlayer:
        def __init__(self, report_error) -> None:
            self.report_error = report_error

        def play(self, paths) -> None:
            events.append(("play", tuple(path.name for path in paths)))

        def stop(self) -> None:
            events.append(("stop", ()))

        async def close(self) -> None:
            self.stop()

    class AudioBackend(FakeBackend):
        def __init__(self) -> None:
            super().__init__()
            self.card_ids = [42, 43]

        def next_card(self) -> ReviewCard | None:
            if not self.card_ids:
                return None
            card_id = self.card_ids[0]
            content = RawCardContent(
                CardTemplateIdentity(1, "Basic", 0, "Card 1"),
                f"question {card_id}",
                f"answer {card_id}",
                front_av=(AVReference("audio", f"front-{card_id}.mp3"),),
                back_av=(
                    AVReference("audio", f"back-{card_id}-1.mp3"),
                    AVReference("audio", "bad%2Fclip.mp3"),
                    AVReference("text to speech", "ja_JP"),
                    AVReference("audio", f"back-{card_id}-2.mp3"),
                ),
            )
            return ReviewCard(card_id, present_card(content), raw_content=content)

        def answer(self, rating: int) -> None:
            self.rating = rating
            self.card_ids.pop(0)

        def media_path(self, filename: str) -> Path:
            if filename == "bad%2Fclip.mp3":
                raise ValueError("unsafe media name")
            return super().media_path(filename)

    monkeypatch.setattr(app_module, "CardAudioPlayer", FakeAudioPlayer)
    backend = AudioBackend()
    profile = ProfilePaths(tmp_path, "test", tmp_path / "collection.anki2")
    app = RepetuiApp(backend, profile, JsonPreferences(tmp_path / "preferences.json"))

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert ("play", ("front-42.mp3",)) in events
        assert not any("back-42" in str(event) for event in events)

        before_redraw = list(events)
        review.on_resize()
        review.renderable_width_changed(39)
        assert events == before_redraw

        await pilot.press("p")
        assert review.card is not None and review.card.id == 42
        assert review.revealed is False
        assert events[-1] == ("play", ("front-42.mp3",))

        await pilot.press("enter")
        assert review.revealed is True
        assert events[-1] == ("play", ("back-42-1.mp3", "back-42-2.mp3"))
        await pilot.press("p")
        assert review.revealed is True
        assert events[-1] == ("play", ("back-42-1.mp3", "back-42-2.mp3"))

        await pilot.press("3")
        assert backend.rating == 3
        assert review.card is not None and review.card.id == 43
        assert review.revealed is False
        assert events[-2:] == [("stop", ()), ("play", ("front-43.mp3",))]

        await pilot.press("escape")
        assert events[-1] == ("stop", ())


@pytest.mark.asyncio
@pytest.mark.parametrize("height", [2, 3, 6])
@pytest.mark.parametrize("has_audio", [False, True])
async def test_audio_practice_hides_every_prompt_until_one_scroll(
    tmp_path, monkeypatch, height, has_audio
) -> None:
    class SilentPlayer:
        def __init__(self, _report): pass
        def play(self, _paths): pass
        def stop(self): pass
        async def close(self): pass

    monkeypatch.setattr(app_module, "CardAudioPlayer", SilentPlayer)
    content = RawCardContent(
        CardTemplateIdentity(73, "Listening", 0, "Card"),
        "<div>青銅</div>", "<hr id=answer>bronze",
        front_av=(AVReference("audio", "question.mp3"),) if has_audio else (),
    )
    app, _ = make_app(tmp_path, content)
    async with app.run_test(size=(40, height)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        await pilot.press("a")
        await pilot.pause()
        scroll = review.query_one("#card-scroll", VerticalScroll)

        def visible() -> str:
            return "\n".join(
                rendered_card_row(review, int(scroll.scroll_y) + i)
                for i in range(scroll.size.height)
            )

        assert "青銅" not in visible()
        await pilot.press("j")
        await pilot.pause()
        assert "青銅" in visible()
        await pilot.press("enter")
        await pilot.pause()
        assert "青銅" not in visible()
        await pilot.press("j")
        await pilot.pause()
        assert "青銅" in visible()
        await pilot.press("a")
        await pilot.pause()
        assert "青銅" in visible()
        assert not app.preferences.audio_practice_mode(app.profile)


@pytest.mark.asyncio
async def test_audio_practice_never_flashes_next_prompt_before_scroll(tmp_path, monkeypatch):
    backend = TwoCardBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    prefs = JsonPreferences(tmp_path / "prefs.json")
    prefs.set_audio_practice_mode(profile, enabled=True)
    app = RepetuiApp(backend, profile, prefs)
    async with app.run_test(size=(40, 3)) as pilot:
        await pilot.press("enter", "j", "enter", "j")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        scroll = review.query_one("#card-scroll", VerticalScroll)
        assert scroll.scroll_y > 0
        card = review.query_one("#card", Static)
        render_line = card.render_line
        visible = []

        def capture(line):
            strip = render_line(line)
            if review.card and review.card.id == 43 and (
                int(scroll.scroll_y) <= line < int(scroll.scroll_y) + scroll.size.height
            ):
                visible.append(strip.text)
            return strip

        monkeypatch.setattr(card, "render_line", capture)
        await pilot.press("3")
        await pilot.pause()
        assert review.card and review.card.id == 43
        assert visible
        assert all("question 43" not in line for line in visible), visible


@pytest.mark.asyncio
async def test_audio_practice_restarts_hidden_on_next_card_and_resize(tmp_path):
    backend = TwoCardBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(backend, profile, JsonPreferences(tmp_path / "prefs.json"))
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "a", "j", "enter", "3")
        await pilot.pause()
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card.id == 43
        scroll = review.query_one("#card-scroll", VerticalScroll)

        def visible() -> str:
            return "\n".join(
                rendered_card_row(review, int(scroll.scroll_y) + i)
                for i in range(scroll.size.height)
            )

        assert "question 43" not in visible()
        await pilot.resize_terminal(40, 3)
        await pilot.pause()
        assert "question 43" not in visible()
        await pilot.press("j")
        await pilot.pause()
        assert "question 43" in visible()


@pytest.mark.asyncio
async def test_audio_practice_settings_toggle_and_shortcut_save_failure(tmp_path, monkeypatch):
    content = RawCardContent(
        CardTemplateIdentity(73, "Listening", 0, "Card"),
        "<br>".join(f"line {i}" for i in range(20)), "answer",
    )
    app, _ = make_app(tmp_path, content)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "G")
        review = app.screen
        assert review.query_one("#card-scroll", VerticalScroll).scroll_y > 0
        await pilot.press("?", "h")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        controls = settings.query_one("#settings-controls")
        controls.index = len(controls.children) - 2
        row = controls.children[controls.index]
        assert str(row.query_one(".control-label").render()) == "Audio practice mode"
        assert str(row.query_one(".control-binding").render()) == "off"
        await pilot.press("space")
        assert str(row.query_one(".control-binding").render()) == "on"
        assert JsonPreferences(app.preferences.path).audio_practice_mode(app.profile)
        await pilot.press("escape")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.query_one("#card-scroll", VerticalScroll).scroll_y == 0

        def fail_save(*_args, **_kwargs):
            raise OSError("disk unavailable")

        monkeypatch.setattr(app.preferences, "set_audio_practice_mode", fail_save)
        await pilot.press("a")
        assert app.preferences.audio_practice_mode(app.profile)
        assert any("Could not save audio practice" in n.message for n in app._notifications)


@pytest.mark.asyncio
async def test_copy_whole_card_before_and_after_reveal_at_40x6(tmp_path, monkeypatch) -> None:
    import subprocess

    content = RawCardContent(
        CardTemplateIdentity(73, "Copy", 0, "Card"),
        "<div>Question 日本語</div><div>A. First choice</div><div>B. Second choice</div>",
        "<hr id=answer><h2>Answer</h2><p>Correct 日本語</p>"
        "<h2>Explanation</h2><p>" + "Full explanation. " * 30 + "</p>",
    )
    copied = []

    def capture_copy(command, **kwargs):
        assert command == ["pbcopy"]
        copied.append(kwargs["input"].decode("utf-8"))

    app, backend = make_app(tmp_path, content)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        monkeypatch.setattr("repetui.app.subprocess.run", capture_copy)
        monkeypatch.setattr("repetui.app.sys.platform", "darwin")
        await pilot.press("y")
        assert copied == [review.card.presentation.front.text]
        assert "Correct" not in copied[-1]
        assert review.revealed is False
        assert backend.rating is None

        await pilot.press("enter")
        section = review.card.presentation.back.sections[-1]
        app.preferences.set_mode(content.identity, section.id, SectionMode.FOLD)
        review.preferences_changed()
        await pilot.press("y")
        assert "Correct 日本語" in copied[-1]
        assert "Full explanation. " * 29 in copied[-1]
        assert copied[-1].startswith(review.card.presentation.front.text)
        assert "2/1/7" not in copied[-1]
        assert backend.rating is None

        def failed_copy(*args, **kwargs):
            raise subprocess.TimeoutExpired("pbcopy", 5)

        monkeypatch.setattr("repetui.app.subprocess.run", failed_copy)
        await pilot.press("y")
        assert any("Could not copy" in notice.message for notice in app._notifications)
        assert review.revealed is True
        assert backend.rating is None


@pytest.mark.asyncio
async def test_copy_card_uses_terminal_clipboard_with_custom_binding(tmp_path, monkeypatch) -> None:
    content = RawCardContent(
        CardTemplateIdentity(73, "Copy", 0, "Card"), "Question", "<hr id=answer>Answer",
    )
    preferences = JsonPreferences(tmp_path / "preferences.json")
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    preferences.set_review_controls(
        profile, ReviewControls.defaults().with_binding(ReviewAction.COPY_CARD, "c"),
    )
    app, backend = make_app(tmp_path, content, preferences)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        monkeypatch.setattr("repetui.app.sys.platform", "linux")
        await pilot.press("y")
        assert app.clipboard == ""
        await pilot.press("c")
        assert app.clipboard == "Question"
        assert backend.rating is None


@pytest.mark.asyncio
async def test_exam_choices_stay_separate_and_scroll_at_40x6(tmp_path) -> None:
    options = [
        "A. Increase memory",
        "B. Add an internet gateway",
        "C. Use a durable queue for retries and temporary consumer failures",
        "D. Increase concurrency",
    ]
    content = RawCardContent(
        CardTemplateIdentity(73, "Exam", 0, "Card"),
        "<div>How should failed work be buffered?</div><p>Choose 1.</p>"
        + "".join(f"<div>{option}</div>" for option in options),
        "<hr id=answer>Use a durable queue.",
    )
    app, _ = make_app(tmp_path, content)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert "\n".join(options) in rendered_text(review)
        await pilot.press("G")
        await pilot.pause()
        assert review.query_one("#card-scroll", VerticalScroll).scroll_y > 0
        assert "D. Increase concurrency" in rendered_text(review)


@pytest.mark.asyncio
@pytest.mark.parametrize("saved_profile", [False, True])
async def test_grammar_answer_underlines_at_40x6(tmp_path, saved_profile) -> None:
    identity = CardTemplateIdentity(73, "Grammar", 0, "Meaning")
    content = RawCardContent(
        identity,
        "<div>日本語の文</div><p>What is happening?</p>",
        '<div>日本語の<span class="grammar-phrase">文</span></div>'
        '<p><span class="grammar-meaning">Meaning</span> here.</p>',
        (
            SourceField("Sentence", "日本語の文"),
            SourceField("Question", "What is happening?"),
            SourceField("Answer", '日本語の<span class="grammar-phrase">文</span>'),
            SourceField(
                "Translation",
                '<span class="grammar-meaning">Meaning</span> here.',
            ),
        ),
        card_css=(
            ".grammar-phrase,.grammar-meaning{text-decoration:underline}"
        ),
    )
    preferences = JsonPreferences(tmp_path / "preferences.json")
    if saved_profile:
        preferences.set_field_profile(
            identity,
            TemplateFieldProfile(("Sentence",), ("Answer", "Translation"), ("Question",)),
        )
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        if saved_profile:
            assert "What is happening?" not in rendered_text(review)

        await pilot.press("enter")
        card = review.query_one("#card", Static).render()
        underlined = {
            card.plain[span.start : span.end]
            for span in card.spans
            if "underline" in str(span.style)
        }
        assert underlined == {"文", "Meaning"}


@pytest.mark.asyncio
async def test_readings_toggle_inline_on_current_card_at_40x6(tmp_path) -> None:
    content = RawCardContent(
        CardTemplateIdentity(73, "Grammar", 0, "Meaning"),
        "道[みち]へ。",
        "<hr id=answer>気[き]をつける。",
    )
    app, _ = make_app(tmp_path, content)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        card = review.query_one("#card", Static)
        assert "道[みち]へ。" not in str(card.render())

        await pilot.press("r")
        assert app.screen is review
        assert "道[みち]へ。" in str(card.render())
        assert "気[き]" not in str(card.render())

        await pilot.press("enter")
        assert "気[き]をつける。" in str(card.render())

        await pilot.press("r")
        assert app.screen is review
        assert "道[みち]へ。" not in str(card.render())
        assert "気[き]をつける。" not in str(card.render())


@pytest.mark.asyncio
async def test_hover_does_not_open_a_furigana_overlay(tmp_path) -> None:
    content = RawCardContent(
        CardTemplateIdentity(73, "Grammar", 0, "Meaning"),
        "道[みち]へ。",
        "answer",
    )
    app, _ = make_app(tmp_path, content)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        card = review.query_one("#card", Static)
        await pilot.hover(card, offset=(0, 0))
        await pilot.pause()
        assert app.screen is review
        assert "道へ。" in str(card.render())
        assert "みち" not in str(card.render())
        assert not review.query("#furigana-tip")


@pytest.mark.asyncio
async def test_field_profile_answer_sections_keep_saved_fold_behavior(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    preferences.set_field_profile(
        content.identity,
        TemplateFieldProfile(("Question",), ("Answer",)),
    )
    preferences.set_mode(content.identity, "back:field:answer", SectionMode.FOLD)
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert "› Answer" in rendered_text(review)
        assert "actual answer" not in rendered_text(review)

        await pilot.press("space")

        assert "▾ Answer\nactual answer" in rendered_text(review)
        assert preferences.mode(
            content.identity, "back:field:answer"
        ) is SectionMode.FOLD


@pytest.mark.asyncio
async def test_dynamic_template_offers_one_time_field_setup_at_40x6(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.pause()

        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)
        assert setup.size == (40, 6)
        rows = list(setup.query_one("#field-profile-fields").children)
        assert [str(row.query_one(".field-name").render()) for row in rows] == [
            "Question",
            "Answer",
            "Identifier",
        ]
        assert [str(row.query_one(".field-role").render()) for row in rows] == [
            "prompt",
            "answer",
            "auto",
        ]

        await pilot.press("enter")

        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert "actual question" in rendered_text(review)
        assert "internal-id" not in rendered_text(review)
        assert preferences.field_profile(content.identity) == TemplateFieldProfile(
            ("Question",),
            ("Answer",),
        )


@pytest.mark.asyncio
async def test_field_setup_live_preview_tracks_unsaved_role_changes(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(100, 14)) as pilot:
        await pilot.press("enter")
        await pilot.pause()

        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)
        fields = setup.query_one("#field-profile-fields")
        preview = setup.query_one("#field-profile-preview-pane")
        preview_card = setup.query_one("#field-profile-preview-card", Static)
        assert fields.display is True
        assert preview.display is True
        assert "actual question" in str(preview_card.render())
        assert "actual answer" not in str(preview_card.render())

        await pilot.press("v")
        assert "actual answer" in str(preview_card.render())

        await pilot.press("j", "j", "space")
        assert "internal-id" in str(preview_card.render())
        assert preferences.field_profile(content.identity) is None


@pytest.mark.asyncio
async def test_field_setup_live_preview_uses_saved_section_modes(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    preferences.set_mode(content.identity, "back:field:answer", SectionMode.FOLD)
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(100, 14)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)

        await pilot.press("v")

        preview = str(
            setup.query_one("#field-profile-preview-card", Static).render()
        )
        assert "› Answer" in preview
        assert "actual answer" not in preview


@pytest.mark.asyncio
async def test_field_setup_live_preview_uses_current_review_counts(tmp_path) -> None:
    app, _ = make_app(
        tmp_path,
        dynamic_card(),
        counts=DueCounts(1, 0, 3),
    )

    async with app.run_test(size=(100, 14)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)

        preview = str(
            setup.query_one("#field-profile-preview-card", Static).render()
        )
        assert "1/0/3" in preview


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("layout", "expected"),
    (
        (AnswerLayout.COMPACT, "one  ·  two"),
        (AnswerLayout.STACKED, "one  · First\ntwo  · Second"),
    ),
)
async def test_field_setup_live_preview_uses_saved_answer_layout(
    tmp_path, layout, expected
) -> None:
    identity = CardTemplateIdentity(902, "Multi", 0, "Card 1")
    content = RawCardContent(
        identity,
        "question",
        "<hr id=answer>one two",
        (
            SourceField("Question", "question"),
            SourceField("First", "one"),
            SourceField("Second", "two"),
        ),
    )
    preferences = JsonPreferences(tmp_path / "preferences.json")
    preferences.set_field_profile(
        identity, TemplateFieldProfile(("Question",), ("First", "Second"))
    )
    preferences.set_answer_layout(identity, layout)
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(100, 14)) as pilot:
        await pilot.press("enter", "?", "G", "space")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)

        await pilot.press("v")

        preview = str(
            setup.query_one("#field-profile-preview-card", Static).render()
        )
        assert expected in preview


@pytest.mark.asyncio
async def test_field_setup_switches_between_fields_and_preview_at_40x6(tmp_path) -> None:
    app, _ = make_app(tmp_path, dynamic_card())

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)
        fields = setup.query_one("#field-profile-fields")
        preview = setup.query_one("#field-profile-preview-pane")
        assert fields.display is True
        assert preview.display is False

        await pilot.press("p")
        assert fields.display is False
        assert preview.display is True
        assert preview.region == (0, 1, 40, 4)

        await pilot.resize_terminal(100, 14)
        await pilot.pause()
        assert fields.display is True
        assert preview.display is True


@pytest.mark.asyncio
async def test_field_setup_invalid_draft_cannot_be_saved(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(100, 14)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)

        await pilot.press("space")

        preview = str(
            setup.query_one("#field-profile-preview-card", Static).render()
        )
        assert "choose at least one prompt and answer field" in preview.lower()

        await pilot.press("enter")
        assert app.screen is setup
        assert preferences.field_profile(content.identity) is None


@pytest.mark.asyncio
async def test_field_setup_cancel_discards_modified_draft(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)

        await pilot.press("j", "j", "space", "p", "v")
        preview = str(setup.query_one("#field-profile-preview-card", Static).render())
        assert "internal-id" in preview

        await pilot.press("escape")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert preferences.field_profile(content.identity) is None
        assert "internal-id" not in rendered_text(review)


@pytest.mark.asyncio
async def test_field_setup_preview_does_not_read_backend_on_draft_changes(
    tmp_path, monkeypatch
) -> None:
    app, backend = make_app(tmp_path, dynamic_card())

    async with app.run_test(size=(100, 14)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)

        def unavailable_counts() -> DueCounts:
            raise BackendError("collection intentionally unavailable")

        monkeypatch.setattr(backend, "counts", unavailable_counts)
        await pilot.press("j", "j", "space", "v")

        preview = str(setup.query_one("#field-profile-preview-card", Static).render())
        assert "internal-id" in preview


@pytest.mark.asyncio
async def test_suggest_layout_updates_only_draft_until_saved_at_40x6(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    app, backend = make_app(tmp_path, content, preferences)

    def variant(index: int) -> RawCardContent:
        return RawCardContent(
            content.identity,
            content.front_html.replace("actual question", f"question {index}"),
            content.back_html.replace("actual question", f"question {index}").replace(
                "actual answer", f"answer {index}"
            ),
            (
                SourceField("Identifier", f"internal-{index}"),
                SourceField("Question", f"question {index}"),
                SourceField("Answer", f"answer {index}"),
            ),
        )

    backend.sample_contents = (variant(1), variant(2))

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)

        await pilot.press("j", "j", "space")
        rows = tuple(setup.query("FieldProfileItem"))
        assert rows[2].role.value == "prompt"

        await pilot.press("a")

        rows = tuple(setup.query("FieldProfileItem"))
        assert rows[2].role.value == "auto"
        assert preferences.field_profile(content.identity) is None
        await pilot.press("p")
        assert "internal-id" not in str(
            setup.query_one("#field-profile-preview-card", Static).render()
        )

        await pilot.press("enter")
        assert preferences.field_profile(content.identity) == TemplateFieldProfile(
            ("Question",), ("Answer",)
        )


@pytest.mark.asyncio
async def test_low_confidence_suggestion_preserves_manual_draft(tmp_path) -> None:
    content = dynamic_card()
    app, backend = make_app(tmp_path, content)
    assert backend.sample_contents == ()

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)
        await pilot.press("j", "j", "space", "a")

        rows = tuple(setup.query("FieldProfileItem"))
        assert rows[2].role.value == "prompt"
        assert app.screen is setup


@pytest.mark.asyncio
async def test_failed_suggestion_read_preserves_manual_draft(tmp_path, monkeypatch) -> None:
    app, backend = make_app(tmp_path, dynamic_card())

    def unavailable_samples(*_args, **_kwargs):
        raise BackendError("collection intentionally unavailable")

    monkeypatch.setattr(backend, "sample_cards", unavailable_samples)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)

        await pilot.press("j", "j", "space", "a")

        rows = tuple(setup.query("FieldProfileItem"))
        assert rows[2].role.value == "prompt"
        assert app.screen is setup


@pytest.mark.asyncio
async def test_sections_settings_reopens_a_saved_field_profile(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    saved = TemplateFieldProfile(("Question",), ("Answer",))
    preferences.set_field_profile(content.identity, saved)
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?")
        assert len(app.screen.query(TemplateFieldsSettingItem)) == 1

        await pilot.press("G", "space")
        await pilot.pause()

        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)
        assert isinstance(app.screen_stack[-2], ReviewScreen)
        rows = list(setup.query_one("#field-profile-fields").children)
        assert [str(row.query_one(".field-name").render()) for row in rows] == [
            "Question",
            "Answer",
            "Identifier",
        ]
        assert [str(row.query_one(".field-role").render()) for row in rows] == [
            "prompt",
            "answer",
            "auto",
        ]


@pytest.mark.asyncio
async def test_sections_settings_can_adapt_a_regular_fielded_template(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = RawCardContent(
        CardTemplateIdentity(901, "Basic fields", 0, "Card 1"),
        "ordinary question",
        "<hr id=answer>ordinary answer",
        (
            SourceField("Front", "ordinary question"),
            SourceField("Back", "ordinary answer"),
            SourceField("Optional", ""),
        ),
    )
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?")
        assert len(app.screen.query(TemplateFieldsSettingItem)) == 1

        await pilot.press("G", "space")
        await pilot.pause()

        setup = app.screen
        assert isinstance(setup, TemplateFieldSetupScreen)
        rows = list(setup.query_one("#field-profile-fields").children)
        assert [str(row.query_one(".field-name").render()) for row in rows] == [
            "Front",
            "Back",
            "Optional",
        ]
        assert [str(row.query_one(".field-role").render()) for row in rows] == [
            "prompt",
            "answer",
            "auto",
        ]


@pytest.mark.asyncio
async def test_reopened_field_setup_preserves_the_saved_field_order(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    base = dynamic_card()
    content = RawCardContent(
        base.identity,
        base.front_html,
        base.back_html + "<div>supporting details</div>",
        base.fields + (SourceField("Details", "supporting details"),),
    )
    preferences.set_field_profile(
        content.identity,
        TemplateFieldProfile(("Question",), ("Details", "Answer")),
    )
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?", "G", "space")
        await pilot.pause()

        rows = list(app.screen.query_one("#field-profile-fields").children)
        assert [str(row.query_one(".field-name").render()) for row in rows] == [
            "Question",
            "Details",
            "Answer",
            "Identifier",
        ]


@pytest.mark.asyncio
async def test_field_setup_reorders_answer_fields_before_saving(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    base = dynamic_card()
    content = RawCardContent(
        base.identity,
        base.front_html,
        base.back_html.replace(
            "<script>prepareAnswer()",
            "<div>supporting details</div><script>prepareAnswer()",
        ),
        base.fields + (SourceField("Details", "supporting details"),),
    )
    preferences.set_field_profile(
        content.identity,
        TemplateFieldProfile(("Question",), ("Answer", "Details")),
    )
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?", "G", "space")
        await pilot.pause()
        assert isinstance(app.screen, TemplateFieldSetupScreen)

        await pilot.press("j", "j", "K", "p", "v")

        preview = str(
            app.screen.query_one("#field-profile-preview-card", Static).render()
        )
        assert preview.index("supporting details") < preview.index("actual answer")
        assert preferences.field_profile(content.identity) == TemplateFieldProfile(
            ("Question",),
            ("Answer", "Details"),
        )

        await pilot.press("enter")

        assert preferences.field_profile(content.identity) == TemplateFieldProfile(
            ("Question",),
            ("Details", "Answer"),
        )
        review = app.screen
        assert isinstance(review, ReviewScreen)
        await pilot.press("enter")
        flow = rendered_text(review)
        assert flow.index("supporting details") < flow.index("actual answer")


@pytest.mark.asyncio
async def test_failed_field_profile_save_stays_recoverable(tmp_path, monkeypatch) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, TemplateFieldSetupScreen)

        def fail_replace(_source, _destination):
            raise OSError("disk unavailable")

        monkeypatch.setattr(Path, "replace", fail_replace)
        await pilot.press("enter")

        assert isinstance(app.screen, TemplateFieldSetupScreen)
        assert str(app.screen.query_one("#field-profile-footer").render()) == (
            "[err] field profile not saved"
        )
        assert preferences.field_profile(content.identity) is None


@pytest.mark.asyncio
async def test_cancelled_field_setup_keeps_safe_inference_without_reprompting(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = dynamic_card()
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, TemplateFieldSetupScreen)

        await pilot.press("escape")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert "actual question" in rendered_text(review)
        assert "internal-id" not in rendered_text(review)
        assert "template controls" not in rendered_text(review)

        review.load_next()
        await pilot.pause()
        assert app.screen is review
        assert preferences.field_profile(content.identity) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("skip_key", ("q", "u", "1", "s", "escape"))
async def test_enabled_completion_celebration_takes_over_full_pane_and_consumes_skip(
    tmp_path, skip_key
) -> None:
    app, backend = make_app(tmp_path)
    app.add_ons.set_enabled("completion-celebration", True)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")

        celebration = app.screen
        assert isinstance(celebration, CompletionCelebrationScreen)
        assert celebration.query_one("#completion-art").region == (0, 0, 40, 6)
        rendered = str(celebration.query_one("#completion-art").render())
        assert "deck complete" in rendered
        assert "Japanese" in rendered
        assert isinstance(app.screen_stack[-2], DeckScreen)
        assert not any(isinstance(screen, ReviewScreen) for screen in app.screen_stack)
        assert backend.rating == 3

        await pilot.press(skip_key)

        assert isinstance(app.screen, DeckScreen)
        assert backend.rating == 3
        assert backend.undo_calls == 0
        assert app.syncing is False
        await pilot.pause(0.2)
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
async def test_completion_celebration_waits_for_the_final_due_card(tmp_path) -> None:
    backend = TwoCardBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
    )
    app.add_ons.set_enabled("completion-celebration", True)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")

        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is not None and review.card.id == 43

        await pilot.press("enter", "3")

        assert isinstance(app.screen, CompletionCelebrationScreen)
        assert review not in app.screen_stack
        assert isinstance(app.screen_stack[-2], DeckScreen)


@pytest.mark.asyncio
async def test_completion_celebration_adapts_to_narrow_resize_and_stays_skippable(
    tmp_path,
) -> None:
    app, _ = make_app(tmp_path)
    app.add_ons.set_enabled("completion-celebration", True)
    app.add_ons.set_setting("completion-celebration", "duration", "long")

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")
        celebration = app.screen
        assert isinstance(celebration, CompletionCelebrationScreen)
        assert isinstance(app.screen_stack[-2], DeckScreen)

        await pilot.resize_terminal(8, 4)
        rendered = str(celebration.query_one("#completion-art").render())
        assert "complete" in rendered

        await pilot.press("escape")
        assert isinstance(app.screen, DeckScreen)
        await pilot.pause(0.2)
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
async def test_completion_celebration_duration_returns_to_decks(
    tmp_path,
) -> None:
    app, _ = make_app(tmp_path)
    app.add_ons.set_enabled("completion-celebration", True)
    app.add_ons.set_setting("completion-celebration", "duration", "short")

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")
        celebration = app.screen
        assert isinstance(celebration, CompletionCelebrationScreen)
        assert isinstance(app.screen_stack[-2], DeckScreen)

        await pilot.pause(0.9)
        assert isinstance(app.screen, DeckScreen)
        await pilot.pause(0.2)
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
async def test_completion_celebration_refreshes_counts_before_showing_decks(
    tmp_path,
) -> None:
    class CountsChangeAfterAnswerBackend(FakeBackend):
        def __init__(self) -> None:
            super().__init__(
                decks=[Deck(1, "Japanese", 0, DueCounts(0, 0, 1))],
                counts=DueCounts(0, 0, 1),
            )

        def answer(self, rating: int) -> None:
            super().answer(rating)
            self._decks = [Deck(1, "Japanese", 0, DueCounts(0, 0, 0))]

    backend = CountsChangeAfterAnswerBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
    )
    app.add_ons.set_enabled("completion-celebration", True)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        decks = app.screen
        assert isinstance(decks, DeckScreen)
        assert "0/0/1" in str(decks.query_one(".deck-row").render())

        await pilot.press("enter", "enter", "3", "escape")

        assert app.screen is decks
        assert "0/0/0" in str(decks.query_one(".deck-row").render())


@pytest.mark.asyncio
async def test_completion_celebration_cleans_timers_on_application_shutdown(
    tmp_path,
) -> None:
    app, _ = make_app(tmp_path)
    app.add_ons.set_enabled("completion-celebration", True)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")
        celebration = app.screen
        assert isinstance(celebration, CompletionCelebrationScreen)
        app.exit()
        await pilot.pause()

    assert celebration._frame_timer is None
    assert celebration._finish_timer is None
    assert app.backend.is_open is False


@pytest.mark.asyncio
async def test_completion_celebration_is_discarded_if_another_screen_takes_over(
    tmp_path,
) -> None:
    app, _ = make_app(tmp_path)
    app.add_ons.set_enabled("completion-celebration", True)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")
        celebration = app.screen
        assert isinstance(celebration, CompletionCelebrationScreen)
        decks = app.screen_stack[-2]
        assert isinstance(decks, DeckScreen)

        app.push_screen(SettingsScreen())
        await pilot.pause()
        assert celebration._frame_timer is None
        assert celebration._finish_timer is None

        app.pop_screen()
        await pilot.pause()
        assert app.screen is decks


@pytest.mark.asyncio
async def test_disabled_completion_celebration_reaches_done_without_takeover(
    tmp_path,
) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")

        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is None
        assert backend.rating == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", (False, True))
async def test_completion_add_on_without_a_cue_keeps_done_screen(
    tmp_path, fails
) -> None:
    def handle(_event, _settings):
        if fails:
            raise RuntimeError("private completion detail")
        return None

    definition = AddOnDefinition(
        id="quiet-completion",
        name="Quiet Completion",
        description="Observe completion without presenting a cue.",
        events=frozenset({AddOnEventType.REVIEW_COMPLETED}),
        settings=(),
        handle=handle,
    )
    app, backend = make_app(tmp_path, add_ons=(definition,))
    app.add_ons.set_enabled(definition.id, True)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")

        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is None
        assert backend.rating == 3


@pytest.mark.asyncio
async def test_completion_duration_uses_the_shared_add_ons_settings_surface(
    tmp_path,
) -> None:
    app, _ = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("?", "h", "enter")

        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        assert settings.tab == "add-ons"
        detail = settings.query_one("#settings-add-on-detail")
        assert [
            (
                str(item.query_one(".add-on-setting-label").render()),
                str(item.query_one(".add-on-setting-value").render()),
            )
            for item in detail.children
        ] == [("enabled", "off"), ("Duration", "medium")]


@pytest.mark.asyncio
async def test_already_empty_and_reopened_review_never_celebrate(tmp_path) -> None:
    app, backend = make_app(tmp_path)
    backend.card_available = False
    app.add_ons.set_enabled("completion-celebration", True)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is None

        await pilot.press("escape", "enter")
        reopened = app.screen
        assert isinstance(reopened, ReviewScreen)
        assert reopened.card is None
        assert backend.rating is None


def real_kanji_card() -> RawCardContent:
    front = (
        '<div class="kanji">粋</div>'
        '<div class="quest">Kanji <b>Meaning</b></div>'
        '<div class="input">[[type:sort_id]]</div>'
    )
    long_mnemonic = " ".join(
        "A stylish rice ceremony makes the unusual shape memorable."
        for _ in range(6)
    )
    return RawCardContent(
        CardTemplateIdentity(204, "kanji Model", 0, "Recognition"),
        front,
        front
        + f"""
        <br><span><b>Meaning:</b> Stylish</span><br>
        <span><b>On&apos;yomi:</b></span> すい
        <span><b>Kun&apos;yomi:</b></span> いき<br>
        <span><b>Radicals:</b></span> 米, 九, 十 (rice, nine, cross)<br><br>
        <u><span><b>Meaning Mnemonic</b></span></u><br><br>
        <span>{long_mnemonic}</span><br><br>
        <u><span><b>Reading Mnemonic</b></span></u><br><br>
        <span>すい sounds like a stylish suit.</span>
        """,
        (
            SourceField("meaning", "Stylish"),
            SourceField("on_yomi", "すい"),
            SourceField("kun_yomi", "いき"),
            SourceField("radicals", "米, 九, 十 (rice, nine, cross)"),
            SourceField("meaning_mnemonic", long_mnemonic),
            SourceField("reading_mnemonic", "すい sounds like a stylish suit."),
        ),
    )


@pytest.mark.asyncio
async def test_decks_are_compact_unboxed_and_keep_identity_plus_counts_at_40x6(
    tmp_path,
) -> None:
    decks = [
        Deck(
            1,
            "完全な統計",
            0,
            DueCounts(8, 17, 213),
        ),
        Deck(2, "完全な統計::日本語", 1, DueCounts(3, 4, 20)),
        Deck(3, "AWS", 0, DueCounts(3, 0, 12)),
    ]
    app, _ = make_app(tmp_path, decks=decks)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, DeckScreen)
        assert str(screen.query_one("#deck-header").render()) == f"decks · repetui {__version__}"
        assert screen.query_one("#deck-header").region.y == 0
        assert len(screen.query("#logo")) == 0
        assert len(screen.query(".quiet-footer")) == 0

        items = list(screen.query("DeckItem"))
        assert len(items) == 2
        first = items[0]
        row = str(first.query_one(".deck-row").render())
        assert row == compose_deck_row(VisibleDeckRow(decks[0], True, False), 40).plain
        assert row.startswith("▸ 完全な統計")
        assert "238" in row
        assert "8/17/213" in row
        assert first.region.y == 1

        await pilot.press("tab")
        child = list(screen.query("DeckItem"))[1]
        assert str(child.query_one(".deck-row").render()).startswith("> 日本語")

        await pilot.resize_terminal(14, 6)
        row = str(child.query_one(".deck-row").render())
        assert "日本語" in row
        assert "27" in row
        assert "3/4/20" not in row

        await pilot.resize_terminal(11, 6)
        row = str(child.query_one(".deck-row").render())
        assert row.startswith("> 日本語")
        assert "27" not in row

        await pilot.resize_terminal(8, 6)
        assert "日本語" in str(child.query_one(".deck-row").render())

        await pilot.resize_terminal(4, 6)
        narrow = str(child.query_one(".deck-row").render())
        assert narrow.startswith("日")
        assert "…" in narrow


@pytest.mark.asyncio
async def test_tab_expands_and_collapses_selected_parent_without_moving_it(
    tmp_path,
) -> None:
    decks = [
        Deck(1, "Japanese", 0, DueCounts(4, 1, 9)),
        Deck(2, "Japanese::Kanji", 1, DueCounts(2, 0, 3)),
        Deck(3, "Japanese::Kanji::N5", 2, DueCounts(1, 0, 1)),
        Deck(4, "Japanese::Vocabulary", 1, DueCounts(2, 1, 6)),
        Deck(5, "AWS", 0, DueCounts(1, 0, 2)),
    ]
    app, _ = make_app(tmp_path, decks=decks)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, DeckScreen)
        view = screen.query_one("#decks")
        assert [item.deck.id for item in screen.query("DeckItem")] == [1, 5]
        assert str(screen.query("DeckItem")[0].query_one(".deck-row").render()).startswith(
            "▸ Japanese"
        )

        await pilot.press("tab")
        assert [item.deck.id for item in screen.query("DeckItem")] == [1, 2, 4, 5]
        assert view.index == 0
        rendered_rows = [
            str(item.query_one(".deck-row").render())
            for item in screen.query("DeckItem")
        ]
        assert rendered_rows[0].startswith("▾ Japanese")
        assert rendered_rows[1].startswith("> ▸ Kanji")
        assert rendered_rows[2].startswith("> Vocabulary")
        assert "▸" not in rendered_rows[2]
        assert "▾" not in rendered_rows[2]

        await pilot.press("j", "tab")
        assert [item.deck.id for item in screen.query("DeckItem")] == [1, 2, 3, 4, 5]
        assert screen.query("DeckItem")[view.index].deck.id == 2

        await pilot.press("tab")
        assert [item.deck.id for item in screen.query("DeckItem")] == [1, 2, 4, 5]
        assert screen.query("DeckItem")[view.index].deck.id == 2


@pytest.mark.asyncio
async def test_leaf_tab_only_flashes_the_selected_row(tmp_path, monkeypatch) -> None:
    decks = [
        Deck(1, "Japanese", 0, DueCounts(4, 1, 9)),
        Deck(2, "Japanese::語彙", 1, DueCounts(2, 1, 6)),
    ]
    app, _ = make_app(tmp_path, decks=decks)

    async with app.run_test(size=(40, 6)) as pilot:
        screen = app.screen
        assert isinstance(screen, DeckScreen)
        await pilot.press("tab", "j")
        view = screen.query_one("#decks")
        leaf = screen.query("DeckItem")[view.index]
        notifications = []
        monkeypatch.setattr(app, "notify", lambda *args, **kwargs: notifications.append(args))

        screen.action_toggle_deck()

        assert leaf.has_class("-leaf-feedback")
        assert view.index == 1
        assert len(app.screen_stack) == 2
        assert notifications == []
        await pilot.pause(0.25)
        assert not leaf.has_class("-leaf-feedback")


@pytest.mark.asyncio
async def test_enter_reviews_selected_parent_and_leaf(tmp_path) -> None:
    decks = [
        Deck(1, "Japanese", 0, DueCounts(4, 1, 9)),
        Deck(2, "Japanese::Kanji", 1, DueCounts(2, 0, 3)),
    ]
    app, backend = make_app(tmp_path, decks=decks)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        assert isinstance(app.screen, ReviewScreen)
        assert backend.begun_deck_ids[-1] == 1

        await pilot.press("escape", "tab", "j", "enter")
        assert isinstance(app.screen, ReviewScreen)
        assert backend.begun_deck_ids[-1] == 2


@pytest.mark.asyncio
async def test_deck_expansion_recovers_from_write_failure(tmp_path, monkeypatch) -> None:
    decks = [
        Deck(1, "Japanese", 0, DueCounts(0, 0, 1)),
        Deck(2, "Japanese::Kanji", 1, DueCounts(0, 0, 1)),
    ]
    app, _ = make_app(tmp_path, decks=decks)
    notifications = []
    monkeypatch.setattr(app, "notify", lambda message, **kwargs: notifications.append(message))
    async with app.run_test(size=(40, 6)) as pilot:
        def fail_replace(_source, _destination):
            raise OSError("disk unavailable")

        with monkeypatch.context() as failure:
            failure.setattr(Path, "replace", fail_replace)
            await pilot.press("tab")

        assert isinstance(app.screen, DeckScreen)
        assert [item.deck.id for item in app.screen.query(DeckItem)] == [1]
        assert not app.preferences.expanded_deck_ids(app.profile)
        assert notifications == ["Deck expansion not saved. Try again."]
        await pilot.press("tab")
        assert [item.deck.id for item in app.screen.query(DeckItem)] == [1, 2]


@pytest.mark.asyncio
async def test_tree_state_survives_review_return_restart_and_backend_refresh(
    tmp_path,
) -> None:
    decks = [
        Deck(1, "Japanese", 0, DueCounts(4, 1, 9)),
        Deck(2, "Japanese::Kanji", 1, DueCounts(2, 0, 3)),
        Deck(3, "AWS", 0, DueCounts(1, 0, 2)),
    ]
    preferences_path = tmp_path / "preferences.json"
    preferences = JsonPreferences(preferences_path)
    app, backend = make_app(tmp_path, preferences=preferences, decks=decks)

    async with app.run_test(size=(40, 6)) as pilot:
        screen = app.screen
        assert isinstance(screen, DeckScreen)
        await pilot.press("tab", "j", "enter")
        assert isinstance(app.screen, ReviewScreen)
        assert backend.begun_deck_ids[-1] == 2

        await pilot.press("escape")
        assert app.screen is screen
        assert [item.deck.id for item in screen.query("DeckItem")] == [1, 2, 3]

        screen.backend_refreshed()
        await pilot.pause()
        assert [item.deck.id for item in screen.query("DeckItem")] == [1, 2, 3]
        assert screen.query("DeckItem")[screen.query_one("#decks").index].deck.id == 2

    restarted, _ = make_app(
        tmp_path,
        preferences=JsonPreferences(preferences_path),
        decks=decks,
    )
    async with restarted.run_test(size=(40, 6)):
        assert [item.deck.id for item in restarted.screen.query("DeckItem")] == [1, 2, 3]


@pytest.mark.asyncio
async def test_sync_reload_keeps_expansion_and_selected_deck(tmp_path) -> None:
    decks = [
        Deck(1, "Japanese", 0, DueCounts(4, 1, 9)),
        Deck(2, "Japanese::Kanji", 1, DueCounts(2, 0, 3)),
        Deck(3, "AWS", 0, DueCounts(1, 0, 2)),
    ]
    app, backend = make_app(
        tmp_path,
        decks=decks,
        syncer=lambda _profile: SyncOutcome(SyncStatus.SYNCED),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        screen = app.screen
        assert isinstance(screen, DeckScreen)
        await pilot.press("tab", "j")

        await pilot.press("s")
        await pilot.pause(1.2)

        assert backend.is_open is True
        assert app.screen is screen
        assert [item.deck.id for item in screen.query("DeckItem")] == [1, 2, 3]
        view = screen.query_one("#decks")
        assert screen.query("DeckItem")[view.index].deck.id == 2


@pytest.mark.asyncio
async def test_sync_refresh_frames_never_expose_internal_deck_item_text(tmp_path) -> None:
    app, _ = make_app(
        tmp_path,
        decks=[Deck(1, "Japanese::WK", 0, DueCounts(0, 0, 117))],
        syncer=lambda _profile: SyncOutcome(SyncStatus.UP_TO_DATE),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("s")
        for _ in range(80):
            assert "DeckItem.-highlight" not in app.export_screenshot()
            await pilot.pause(0.02)

        assert isinstance(app.screen, DeckScreen)
        assert "0/0/117" in str(app.screen.query_one(".deck-row").render())


def test_pending_selected_deck_item_never_renders_its_internal_identifier() -> None:
    row = VisibleDeckRow(
        Deck(1, "Japanese::WK", 0, DueCounts(0, 0, 117)),
        is_parent=False,
        expanded=False,
    )
    item = DeckItem(row)
    item.add_class("-highlight")

    rendered = item.render()
    pending_content = getattr(rendered, "plain", str(rendered))

    assert "DeckItem" not in pending_content
    assert "-highlight" not in pending_content


def test_all_repetui_list_rows_override_textual_identifier_fallback() -> None:
    row_types = {
        value
        for value in vars(app_module).values()
        if isinstance(value, type)
        and value.__module__ == app_module.__name__
        and value is not ListItem
        and issubclass(value, ListItem)
    }

    assert row_types
    assert all(row_type.render is not ListItem.render for row_type in row_types)


@pytest.mark.asyncio
async def test_complete_keyboard_review_loop(tmp_path) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(70, 20)) as pilot:
        assert isinstance(app.screen, DeckScreen)
        await pilot.press("enter")
        assert isinstance(app.screen, ReviewScreen)
        assert "question" in rendered_text(app.screen)
        assert "answer" not in rendered_text(app.screen)
        assert app.screen.query_one("#review-actions").display is False

        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.revealed is True
        assert review.query_one("#review-actions").display is True
        assert "answer" in rendered_text(review)
        assert "reveal" not in str(review.query_one("#review-actions").render())

        await pilot.press("enter")
        assert backend.rating == 3
        assert "Nothing due" in str(review.query_one("#card").render())
        assert str(review.query_one("#card").render()).startswith("done · Japanese")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("key", "rating", "label"),
    (
        ("1", 1, "again"),
        ("2", 2, "hard"),
        ("3", 3, "good"),
        ("4", 4, "easy"),
        ("enter", 3, "good"),
    ),
)
async def test_successful_rating_is_confirmed_on_the_completed_deck(
    tmp_path, key, rating, label
) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", key)
        review = app.screen
        assert isinstance(review, ReviewScreen)

        actions = review.query_one("#review-actions")
        assert backend.rating == rating
        assert review.card is None
        assert actions.display is True
        assert str(actions.render()) == f"rated · {rating} {label}"


@pytest.mark.asyncio
async def test_rebound_rating_confirms_the_action_instead_of_the_pressed_key(
    tmp_path,
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    controls = ReviewControls.defaults().with_binding(ReviewAction.EASY, "e")
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    preferences.set_review_controls(profile, controls)
    app, backend = make_app(tmp_path, preferences=preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "e")
        review = app.screen
        assert isinstance(review, ReviewScreen)

        assert backend.rating == 4
        assert str(review.query_one("#review-actions").render()) == "rated · 4 easy"


@pytest.mark.asyncio
async def test_newest_rating_feedback_survives_rapid_review_and_then_clears(
    tmp_path,
) -> None:
    backend = TwoCardBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "1")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        actions = review.query_one("#review-actions")
        assert review.card is not None and review.card.id == 43
        assert str(actions.render()) == "rated · 1 again"

        await pilot.press("enter", "4")
        assert review.card is None
        assert str(actions.render()) == "rated · 4 easy"

        await pilot.pause(1.05)
        assert actions.display is False


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_read", ["counts", "next_card"])
async def test_committed_rating_refresh_failure_blocks_repeat_and_can_retry(
    tmp_path, monkeypatch, failed_read
) -> None:
    app, backend = make_app(tmp_path)
    original_counts = backend.counts
    original_next_card = backend.next_card
    original_answer = backend.answer
    answers: list[int] = []

    def answer(rating: int) -> None:
        answers.append(rating)
        original_answer(rating)

    def counts() -> DueCounts:
        if backend.rating is not None:
            raise BackendError("private count read failure")
        return original_counts()

    def next_card() -> ReviewCard | None:
        if backend.rating is not None:
            raise BackendError("private next-card read failure")
        return original_next_card()

    monkeypatch.setattr(backend, "answer", answer)
    monkeypatch.setattr(backend, failed_read, counts if failed_read == "counts" else next_card)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")
        await pilot.pause(1.05)

        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is None
        assert "Rating saved" in rendered_text(review)
        assert "Could not refresh cards" in rendered_text(review)
        assert "question" not in rendered_text(review)
        assert answers == [3]

        await pilot.press("3")
        assert answers == [3]

        restored_read = original_counts if failed_read == "counts" else original_next_card
        monkeypatch.setattr(backend, failed_read, restored_read)
        await pilot.press("enter")
        assert "Nothing due" in rendered_text(review)
        assert answers == [3]


@pytest.mark.asyncio
async def test_review_resize_count_failure_enters_recovery_instead_of_crashing(
    tmp_path, monkeypatch
) -> None:
    app, backend = make_app(tmp_path)
    original_counts = backend.counts

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)

        def failed_counts() -> DueCounts:
            raise BackendError("private resize count failure")

        monkeypatch.setattr(backend, "counts", failed_counts)
        await pilot.resize_terminal(41, 6)
        await pilot.pause()

        assert app.screen_stack[-2] is review
        assert review.card is None
        assert "Could not refresh cards" in rendered_text(review)

        monkeypatch.setattr(backend, "counts", original_counts)
        await pilot.pause(1.05)
        await pilot.press("enter")
        assert isinstance(app.screen, ReviewScreen)
        assert review.card is not None


@pytest.mark.asyncio
async def test_undo_restores_the_final_rated_card_and_refreshes_counts(tmp_path) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is None
        count_calls_before = backend.count_calls

        await pilot.press("u")

        assert isinstance(app.screen, OperationStatusPill)
        assert str(app.screen.query_one(".status-pill").render()) == "[ok] undone"
        assert app.screen_stack[-2] is review
        assert backend.undo_calls == 1
        assert review.card is not None
        assert review.revealed is False
        assert backend.count_calls > count_calls_before


@pytest.mark.asyncio
async def test_saved_review_binding_routes_immediately_after_app_start(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    controls = ReviewControls.defaults().with_binding(ReviewAction.UNDO, "z")
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    preferences.set_review_controls(profile, controls)
    app, backend = make_app(tmp_path, preferences=preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is None

        await pilot.press("u")
        assert app.screen is review
        assert backend.undo_calls == 0

        await pilot.press("z")
        assert isinstance(app.screen, OperationStatusPill)
        assert backend.undo_calls == 1


@pytest.mark.asyncio
async def test_unavailable_undo_shows_concise_feedback_without_changing_card(tmp_path) -> None:
    app, backend = make_app(tmp_path)
    backend.undo_available = False

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        current_card = review.card

        await pilot.press("u")

        assert isinstance(app.screen, OperationStatusPill)
        assert str(app.screen.query_one(".status-pill").render()) == (
            "[err] nothing to undo"
        )
        assert review.card is current_card


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("key", "operation", "message"),
    (("b", "bury", "[ok] buried"), ("x", "suspend", "[ok] suspended")),
)
@pytest.mark.parametrize("revealed", [False, True])
async def test_bury_and_suspend_advance_and_refresh_before_or_after_reveal(
    tmp_path, key, operation, message, revealed
) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        if revealed:
            await pilot.press("enter")
        count_calls_before = backend.count_calls

        await pilot.press(key)

        assert isinstance(app.screen, OperationStatusPill)
        assert str(app.screen.query_one(".status-pill").render()) == message
        assert backend.operations == [operation]
        assert review.card is None
        assert backend.count_calls > count_calls_before


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "operation"), (("b", "bury"), ("x", "suspend")))
async def test_bury_and_suspend_advance_to_the_next_queued_card(
    tmp_path, key, operation
) -> None:
    backend = TwoCardBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is not None and review.card.id == 42

        await pilot.press(key)

        assert backend.operations == [operation]
        assert review.card is not None and review.card.id == 43
        assert "question 43" in rendered_text(review)


@pytest.mark.asyncio
async def test_operation_status_dismisses_after_roughly_one_second(tmp_path) -> None:
    app, _ = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        await pilot.press("b")
        popup = app.screen
        assert isinstance(popup, OperationStatusPill)

        await pilot.pause(0.75)
        assert app.screen is popup
        await pilot.pause(0.3)
        assert app.screen is review


@pytest.mark.asyncio
async def test_saved_brief_feedback_duration_controls_success_timeout_at_40x6(
    tmp_path,
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, _ = make_app(tmp_path, preferences=preferences)
    preferences.set_action_feedback_duration(
        app.profile, ActionFeedbackDuration.BRIEF
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "b")
        popup = app.screen
        assert isinstance(popup, OperationStatusPill)
        assert popup.size == (40, 6)

        await pilot.pause(0.25)
        assert app.screen is popup
        await pilot.pause(0.2)
        assert isinstance(app.screen, ReviewScreen)


@pytest.mark.asyncio
async def test_instant_feedback_duration_auto_dismisses_success_at_40x6(
    tmp_path,
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, backend = make_app(tmp_path, preferences=preferences)
    preferences.set_action_feedback_duration(
        app.profile, ActionFeedbackDuration.INSTANT
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "b")
        await pilot.pause()

        assert isinstance(app.screen, ReviewScreen)
        assert backend.operations == ["bury"]


@pytest.mark.asyncio
async def test_undo_enter_continues_once_without_reapplying_or_rating(tmp_path) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3", "u")
        review = app.screen_stack[-2]
        assert isinstance(review, ReviewScreen)
        assert isinstance(app.screen, OperationStatusPill)

        await pilot.press("enter", "enter")
        await pilot.pause(0.2)

        assert app.screen is review
        assert backend.undo_calls == 1
        assert backend.rating == 3
        assert review.card is not None
        assert review.revealed is True


@pytest.mark.asyncio
async def test_escape_dismisses_success_feedback_without_forwarding_primary(tmp_path) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3", "u")
        review = app.screen_stack[-2]
        assert isinstance(review, ReviewScreen)

        await pilot.press("escape")

        assert app.screen is review
        assert backend.undo_calls == 1
        assert review.card is not None
        assert review.revealed is False


@pytest.mark.asyncio
async def test_instant_success_preference_does_not_hide_or_forward_error_feedback(
    tmp_path,
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, backend = make_app(tmp_path, preferences=preferences)
    preferences.set_action_feedback_duration(
        app.profile, ActionFeedbackDuration.INSTANT
    )
    backend.undo_available = False

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "u")
        review = app.screen_stack[-2]
        assert isinstance(review, ReviewScreen)
        assert isinstance(app.screen, OperationStatusPill)

        await pilot.pause(0.1)
        assert isinstance(app.screen, OperationStatusPill)
        await pilot.press("enter")

        assert app.screen is review
        assert review.card is not None
        assert review.revealed is False
        assert backend.undo_calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "message"), (("0", "[ok] flag clear"), ("3", "[ok] flag 3")))
@pytest.mark.parametrize("revealed", [False, True])
async def test_flag_clear_and_set_keep_the_current_card_and_reveal_state(
    tmp_path, key, message, revealed
) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        if revealed:
            await pilot.press("enter")
        current_card = review.card
        count_calls_before = backend.count_calls

        await pilot.press("f")
        assert isinstance(app.screen, FlagSelectionPill)
        surface = app.screen.query_one(".status-pill")
        assert str(surface.render()) == "[?] flag 0–7 · esc"
        assert surface.region.height == 1
        await pilot.press(key)
        await pilot.pause()

        assert isinstance(app.screen, OperationStatusPill)
        assert str(app.screen.query_one(".status-pill").render()) == message
        assert backend.flags == [int(key)]
        assert review.card is current_card
        assert review.revealed is revealed
        assert backend.count_calls > count_calls_before


@pytest.mark.asyncio
async def test_escape_cancels_flag_selection_without_changing_or_advancing(tmp_path) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "f")
        review = app.screen_stack[-2]
        assert isinstance(review, ReviewScreen)
        current_card = review.card

        await pilot.press("escape")

        assert app.screen is review
        assert review.card is current_card
        assert review.revealed is True
        assert backend.flags == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "keys", "message"),
    (
        ("undo", ("u",), "[err] undo failed"),
        ("bury", ("b",), "[err] bury failed"),
        ("suspend", ("x",), "[err] suspend failed"),
        ("flag", ("f", "3"), "[err] flag failed"),
    ),
)
async def test_backend_operation_failures_keep_the_current_revealed_card(
    tmp_path, operation, keys, message
) -> None:
    app, backend = make_app(tmp_path)
    backend.fail_operation = operation

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        current_card = review.card

        await pilot.press(*keys)
        await pilot.pause()

        assert isinstance(app.screen, OperationStatusPill)
        rendered = str(app.screen.query_one(".status-pill").render())
        assert rendered == message
        assert "private" not in rendered
        assert review.card is current_card
        assert review.revealed is True


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["undo", "bury", "flag"])
async def test_refresh_failure_is_not_misreported_as_an_operation_failure(
    tmp_path, operation
) -> None:
    app, backend = make_app(tmp_path)
    backend.fail_refresh_after_operation = True

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        current_card = review.card

        keys = {"undo": ("u",), "bury": ("b",), "flag": ("f", "3")}[operation]
        await pilot.press(*keys)
        await pilot.pause()

        assert isinstance(app.screen, OperationStatusPill)
        assert str(app.screen.query_one(".status-pill").render()) == (
            "[err] refresh failed"
        )
        if operation == "flag":
            assert review.card is current_card
            assert review.revealed is True
        else:
            assert review.card is None
            assert "question" not in rendered_text(review)
            assert "Could not refresh cards" in rendered_text(review)


@pytest.mark.asyncio
async def test_flow_uses_one_tiny_row_before_reveal_and_three_content_rows_after(
    tmp_path,
) -> None:
    app, _ = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)

        front = rendered_text(review)
        assert front.startswith("question  · Card 1")
        assert "Japanese" in front
        assert "10" in front
        assert "2/1/7" in front
        assert "\n" not in front
        assert review.query_one("#review-actions").display is False

        await pilot.press("enter")

        assert rendered_text(review).splitlines()[1] == "answer"
        actions = review.query_one("#review-actions")
        assert str(actions.render()) == "1 again  2 hard  3 good  4 easy"
        assert actions.region.y == 5
        assert actions.region.height == 1


@pytest.mark.asyncio
async def test_real_kanji_card_flows_and_scrolls_at_40_by_6(tmp_path) -> None:
    app, _ = make_app(tmp_path, real_kanji_card())

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        front = rendered_text(review)
        assert front.startswith("粋 · Kanji Meaning")
        assert "\n" not in front
        assert "[type answer]" not in front
        assert "Recognition" not in front
        assert "10" in front
        assert "2/1/7" in front

        await pilot.press("enter")
        flow = rendered_text(review)
        assert flow.splitlines()[1:5] == [
            "Stylish  · Meaning",
            "すい  · On'yomi",
            "いき  · Kun'yomi",
            "米, 九, 十 (rice, nine, cross)  · Radicals",
        ]
        assert "Meaning Mnemonic · A stylish rice ceremony" in flow
        assert flow.count("makes the unusual shape memorable.") == 6
        assert "Reading Mnemonic · すい sounds like a stylish suit." in flow

        scroll = review.query_one("#card-scroll")
        assert scroll.max_scroll_y > 0
        await pilot.press("G")
        assert scroll.scroll_y == scroll.max_scroll_y


@pytest.mark.asyncio
async def test_review_counts_stay_on_first_rendered_row_when_answer_adds_scrollbar(
    tmp_path,
) -> None:
    long_answer = " ".join("日本語の長い説明。" for _ in range(30))
    content = RawCardContent(
        CardTemplateIdentity(204, "Japanese Vocabulary", 0, "Recognition"),
        "語彙",
        f"<hr id=answer><h2>Meaning</h2><p>{long_answer}</p>",
    )
    app, _ = make_app(tmp_path, content, counts=DueCounts(9, 5, 114))

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert rendered_card_row(review, 0).endswith("128 9/5/114")
        card_width_before_reveal = review.query_one("#card").size.width

        await pilot.press("enter")

        scroll = review.query_one("#card-scroll")
        assert scroll.show_vertical_scrollbar is True
        assert review.query_one("#card").size.width == card_width_before_reveal
        assert rendered_card_row(review, 0).endswith("128 9/5/114")
        assert "9/5/114" not in rendered_card_row(review, 1)

        await pilot.resize_terminal(16, 6)
        assert rendered_card_row(review, 0).endswith("9/5/114")
        assert "128" not in rendered_card_row(review, 0)
        assert "語彙" in rendered_card_row(review, 0)

        await pilot.resize_terminal(12, 6)
        assert rendered_card_row(review, 0).endswith("9/5/114")
        assert "語彙" not in rendered_card_row(review, 0)
        assert "語彙" in rendered_card_row(review, 1)

        await pilot.resize_terminal(40, 6)
        first_row = rendered_card_row(review, 0)
        await pilot.press("G", "?")
        assert isinstance(app.screen, SettingsScreen)
        await pilot.press("escape")
        assert app.screen is review
        assert rendered_card_row(review, 0) == first_row


@pytest.mark.asyncio
async def test_flow_collapses_metadata_in_order_before_card_content(tmp_path) -> None:
    app, _ = make_app(tmp_path)

    async with app.run_test(size=(90, 20)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        full = rendered_text(review)
        assert "question" in full
        assert "Card 1" in full
        assert "Japanese" in full
        assert "10" in full
        assert "2/1/7" in full

        await pilot.resize_terminal(35, 6)
        no_deck = rendered_text(review)
        assert "question" in no_deck
        assert "Japanese" not in no_deck
        assert "2/1/7" in no_deck
        assert "10" in no_deck
        assert "Card 1" in no_deck

        await pilot.resize_terminal(25, 6)
        no_descriptor = rendered_text(review)
        assert "2/1/7" in no_descriptor
        assert "10" in no_descriptor
        assert "Card 1" not in no_descriptor

        await pilot.resize_terminal(16, 6)
        no_total = rendered_text(review)
        assert "10" not in no_total
        assert "2/1/7" in no_total
        assert "question" in rendered_card_row(review, 0)

        await pilot.resize_terminal(14, 6)
        assert rendered_card_row(review, 0).endswith("2/1/7")
        assert rendered_card_row(review, 1) == "question"


@pytest.mark.asyncio
async def test_long_prompt_and_back_are_complete_and_vim_scrollable_in_tiny_pane(
    tmp_path,
) -> None:
    prompt = "Which storage design remains reliable when every piece of metadata disappears?"
    details = "\n".join(f"detail line {index}" for index in range(30))
    content = RawCardContent(
        CardTemplateIdentity(9, "Architecture", 0, "Long explanation"),
        prompt,
        f"<hr id=answer><h2>Details</h2><pre>{details}</pre>",
    )
    app, _ = make_app(tmp_path, content)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        front = rendered_text(review)
        assert front.splitlines()[0].endswith("2/1/7")
        assert "\n".join(front.splitlines()[1:]) == prompt
        assert "detail line" not in rendered_text(review)

        await pilot.press("enter")
        flow = rendered_text(review)
        assert "Details" in flow
        assert "detail line 29" in flow

        scroll = review.query_one("#card-scroll")
        assert scroll.max_scroll_y > 0
        await pilot.press("G")
        assert scroll.scroll_y == scroll.max_scroll_y
        await pilot.press("g")
        assert scroll.scroll_y == 0
        await pilot.press("j")
        assert scroll.scroll_y > 0
        await pilot.press("k")
        assert scroll.scroll_y == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "front_fragment", "back_fragments", "scrolls"),
    [
        (
            RawCardContent(
                CardTemplateIdentity(301, "AWS SAA-C03", 0, "Architecture choice"),
                "Which service decouples producers from consumers?",
                """<hr id=answer>
                <h2>Answer</h2><p>Amazon SQS</p>
                <h2>Why</h2><p>A durable queue buffers messages while consumers
                scale independently.</p>
                <h2>Exam trap</h2><p>SNS fans out notifications; it does not retain
                a queue for a slow consumer.</p>
                """,
            ),
            "Which service decouples",
            ("Amazon SQS", "scale independently", "SNS fans out"),
            True,
        ),
        (
            RawCardContent(
                CardTemplateIdentity(302, "Custom", 0, "Unsupported markup"),
                "<question-shell>What survives unknown markup?</question-shell>",
                """<hr id=answer><answer-shell>
                <mystery-box>All visible answer text survives safely.</mystery-box>
                </answer-shell>""",
            ),
            "What survives unknown markup?",
            ("All visible answer text survives safely.",),
            False,
        ),
    ],
)
async def test_aws_and_unknown_templates_remain_complete_in_tiny_flow(
    tmp_path,
    content,
    front_fragment,
    back_fragments,
    scrolls,
) -> None:
    app, _ = make_app(tmp_path, content)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert front_fragment in rendered_text(review)
        assert all(fragment not in rendered_text(review) for fragment in back_fragments)

        await pilot.press("enter")
        flow = rendered_text(review)
        assert all(fragment in flow for fragment in back_fragments)
        assert (review.query_one("#card-scroll").max_scroll_y > 0) is scrolls


@pytest.mark.asyncio
async def test_back_sections_show_fold_hide_and_expand_temporarily(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    identity = japanese_card().identity
    preferences.set_mode(identity, "back:heading:mnemonic", SectionMode.FOLD)
    preferences.set_mode(identity, "back:heading:examples", SectionMode.HIDE)
    app, _ = make_app(tmp_path, japanese_card(), preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert "そう" not in rendered_text(review)
        assert "burial" not in rendered_text(review)
        assert "Flowers" not in rendered_text(review)
        await pilot.press("enter")

        flow = rendered_text(review)
        first_row = rendered_card_row(review, 0)
        assert "そう  · Reading" in flow
        assert "burial; interment  · Meaning" in flow
        assert "› Mnemonic" in flow
        assert "Flowers laid upon a grave." not in flow
        assert "Examples" not in flow
        assert "葬式" not in flow

        await pilot.press("space")
        assert "▾ Mnemonic\nFlowers laid upon a grave." in rendered_text(review)
        assert rendered_card_row(review, 0) == first_row
        assert preferences.mode(
            identity, "back:heading:mnemonic"
        ) is SectionMode.FOLD

        await pilot.press("space")
        assert "Flowers laid upon a grave." not in rendered_text(review)
        assert rendered_card_row(review, 0) == first_row


@pytest.mark.asyncio
async def test_settings_replace_tiny_screen_and_edit_the_current_template(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = japanese_card()
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.press("?")

        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        assert settings.size.width == 40
        assert settings.size.height == 6
        assert str(settings.query_one("#settings-header").render()) == "settings"

        await pilot.press("j", "space")
        assert preferences.mode(
            content.identity, "back:heading:reading"
        ) is SectionMode.FOLD

        await pilot.press("h")
        assert settings.query_one("#settings-sections").display is False
        assert settings.query_one("#settings-controls").display is True
        first_control = settings.query_one("#settings-controls").children[0]
        assert str(first_control.query_one(".control-binding").render()) == "enter"

        await pilot.press("escape")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        await pilot.press("enter")
        assert "› Reading" in rendered_text(review)
        assert "そう" not in rendered_text(review)


@pytest.mark.asyncio
async def test_sections_settings_toggle_answer_layout_for_the_current_template(
    tmp_path,
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = japanese_card()
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        layout_row = settings.query_one("#settings-sections").children[0]
        assert str(layout_row.query_one(".setting-label").render()) == "answer layout"
        assert str(layout_row.query_one(".setting-mode").render()) == "stacked"

        await pilot.press("space")
        assert preferences.answer_layout(content.identity) is AnswerLayout.COMPACT
        assert str(layout_row.query_one(".setting-mode").render()) == "compact"

        await pilot.press("escape", "enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert "Reading · そう" in rendered_text(review)

        await pilot.press("?")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        layout_row = settings.query_one("#settings-sections").children[0]
        assert str(layout_row.query_one(".setting-mode").render()) == "compact"

        await pilot.press("space", "escape")
        assert preferences.answer_layout(content.identity) is AnswerLayout.STACKED
        flow = rendered_text(review)
        assert "そう  · Reading\nburial; interment  · Meaning" in flow
        assert "Meaning · burial; interment" not in flow


@pytest.mark.asyncio
async def test_controls_tab_lists_every_review_action_and_binding_at_40x6(tmp_path) -> None:
    app, _ = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?", "h")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)

        controls = settings.query_one("#settings-controls")
        assert controls.display is True
        assert controls.region == (0, 2, 40, 3)
        rows = list(controls.children)
        assert len(rows) == 17
        rendered_rows = [
            (
                str(row.query_one(".control-label").render()),
                str(row.query_one(".control-binding").render()),
            )
            for row in rows
        ]
        assert rendered_rows == [
            ("Reveal / Good", "enter"),
            ("Again", "1"),
            ("Hard", "2"),
            ("Good", "3"),
            ("Easy", "4"),
            ("Undo", "u"),
            ("Bury", "b"),
            ("Suspend", "x"),
            ("Flag", "f"),
            ("Readings", "r"),
            ("Replay audio", "p"),
            ("View picture", "v"),
            ("Copy card", "y"),
            ("Toggle audio practice", "a"),
            ("Sync", "s"),
            ("Audio practice mode", "off"),
            ("Action feedback duration", "Normal"),
        ]
        assert settings.query_one("#settings-footer").region == (0, 5, 40, 1)
        assert str(settings.query_one("#settings-footer").render()) == (
            "j/k · enter/space · bs default · esc"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("section", [False, True])
async def test_section_settings_recover_from_write_failure(
    tmp_path, monkeypatch, section
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, _ = make_app(tmp_path, preferences=preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        if section:
            await pilot.press("j")
        identity = settings.card.identity

        def fail_replace(_source, _destination):
            raise OSError("disk unavailable")

        with monkeypatch.context() as failure:
            failure.setattr(Path, "replace", fail_replace)
            await pilot.press("space")

        assert app.screen is settings
        assert "not saved" in str(settings.query_one("#settings-footer").render())
        assert preferences.answer_layout(identity) is AnswerLayout.STACKED
        section_id = settings.card.presentation.back.sections[0].id
        assert preferences.mode(identity, section_id) is SectionMode.SHOW
        await pilot.press("space")
        if section:
            assert preferences.mode(identity, section_id) is SectionMode.FOLD
        else:
            assert preferences.answer_layout(identity) is AnswerLayout.COMPACT


@pytest.mark.asyncio
async def test_action_feedback_duration_cycles_in_settings_and_recovers_from_write_failure(
    tmp_path, monkeypatch
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, _ = make_app(tmp_path, preferences=preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?", "h", "G")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        row = settings.query_one("#settings-controls").children[-1]
        assert str(row.query_one(".control-label").render()) == (
            "Action feedback duration"
        )
        assert str(row.query_one(".control-binding").render()) == "Normal"

        await pilot.press("space")
        assert (
            preferences.action_feedback_duration(app.profile)
            is ActionFeedbackDuration.RELAXED
        )
        assert str(row.query_one(".control-binding").render()) == "Relaxed"

        def fail_replace(_source, _destination):
            raise OSError("disk unavailable")

        monkeypatch.setattr(Path, "replace", fail_replace)
        await pilot.press("space")

        assert app.screen is settings
        assert (
            preferences.action_feedback_duration(app.profile)
            is ActionFeedbackDuration.RELAXED
        )
        assert str(settings.query_one("#settings-footer").render()) == (
            "[err] feedback duration not saved"
        )


@pytest.mark.asyncio
async def test_add_ons_tab_enables_and_configures_registered_add_on_at_40x6(
    tmp_path,
) -> None:
    definition = AddOnDefinition(
        id="completion-celebration",
        name="Completion Celebration",
        description="Celebrate the final due card.",
        events=frozenset({AddOnEventType.RATING_ACCEPTED}),
        settings=(
            ToggleSetting("sparkles", "Sparkles"),
            ChoiceSetting("duration", "Duration", ("short", "long"), "short"),
            NumberSetting("density", "Density", 1, 3, 1, 1),
        ),
        handle=lambda _event, _settings: None,
    )
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, _ = make_app(tmp_path, preferences=preferences, add_ons=(definition,))

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("?", "h")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        assert settings.tab == "add-ons"
        registry = settings.query_one("#settings-add-ons")
        assert registry.region == (0, 2, 40, 3)
        row = registry.children[0]
        assert str(row.query_one(".add-on-label").render()) == "Completion Celebration"
        assert str(row.query_one(".add-on-state").render()) == "off"

        await pilot.press("space", "enter")
        assert app.add_ons.is_enabled(definition.id) is True
        detail = settings.query_one("#settings-add-on-detail")
        assert detail.display is True
        assert [
            str(item.query_one(".add-on-setting-label").render())
            for item in detail.children
        ] == ["enabled", "Sparkles", "Duration", "Density"]

        await pilot.press("j", "space")
        assert app.add_ons.setting_values(definition.id)["sparkles"] is True

        await pilot.press("escape")
        assert registry.display is True

        await pilot.press("escape", "enter", "?", "l")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        assert settings.tab == "add-ons"
        assert settings.query_one("#settings-add-ons").display is True


@pytest.mark.asyncio
async def test_enabled_add_on_receives_review_events_at_accepted_transitions(
    tmp_path,
) -> None:
    received: list[AddOnEvent] = []
    definition = AddOnDefinition(
        id="review-observer",
        name="Review Observer",
        description="Observe review transitions.",
        events=frozenset(AddOnEventType),
        settings=(),
        handle=lambda event, _settings: received.append(event),
    )
    app, backend = make_app(tmp_path, add_ons=(definition,))
    app.add_ons.set_enabled(definition.id, True)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")

        assert backend.rating == 3
        assert received == [
            AddOnEvent(AddOnEventType.REVIEW_STARTED, deck_name="Japanese"),
            AddOnEvent(
                AddOnEventType.RATING_ACCEPTED,
                deck_name="Japanese",
                rating=3,
            ),
            AddOnEvent(AddOnEventType.REVIEW_COMPLETED, deck_name="Japanese"),
        ]


@pytest.mark.asyncio
async def test_add_on_presentation_cue_is_rendered_by_repetui(tmp_path, monkeypatch) -> None:
    definition = AddOnDefinition(
        id="review-acknowledgement",
        name="Review Acknowledgement",
        description="Acknowledge starting a review.",
        events=frozenset({AddOnEventType.REVIEW_STARTED}),
        settings=(),
        handle=lambda _event, _settings: PresentationCue(
            PresentationCueType.NOTICE,
            message="Review started.",
        ),
    )
    app, _ = make_app(tmp_path, add_ons=(definition,))
    app.add_ons.set_enabled(definition.id, True)
    notifications = []
    monkeypatch.setattr(
        app,
        "notify",
        lambda *args, **kwargs: notifications.append((args, kwargs)),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")

        assert notifications == [(('Review started.',), {})]


@pytest.mark.asyncio
async def test_failing_add_on_cannot_interrupt_rating_or_expose_private_error(
    tmp_path, monkeypatch
) -> None:
    def fail(_event, _settings):
        raise RuntimeError("private add-on detail")

    definition = AddOnDefinition(
        id="broken-feedback",
        name="Broken Feedback",
        description="A failing test add-on.",
        events=frozenset({AddOnEventType.REVIEW_COMPLETED}),
        settings=(),
        handle=fail,
    )
    app, backend = make_app(tmp_path, add_ons=(definition,))
    app.add_ons.set_enabled(definition.id, True)
    notifications = []
    monkeypatch.setattr(
        app,
        "notify",
        lambda *args, **kwargs: notifications.append((args, kwargs)),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "enter", "3")

        assert backend.rating == 3
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is None
        assert notifications == [
            (("Broken Feedback add-on failed.",), {"severity": "warning"})
        ]


@pytest.mark.asyncio
async def test_non_conflicting_control_rebind_saves_and_routes_immediately(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, backend = make_app(tmp_path, preferences=preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?", "h")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        await pilot.press("j", "j", "j", "j", "j", "enter")
        assert str(settings.query_one("#settings-footer").render()).startswith(
            "[?] Undo · press key"
        )

        await pilot.press("z")

        undo_row = settings.query_one("#settings-controls").children[5]
        assert str(undo_row.query_one(".control-binding").render()) == "z"
        assert preferences.review_controls(app.profile).binding(ReviewAction.UNDO) == "z"

        await pilot.press("escape", "enter", "3", "z")
        assert isinstance(app.screen, OperationStatusPill)
        assert backend.undo_calls == 1


@pytest.mark.asyncio
async def test_control_conflict_requires_confirmation_and_leaves_displaced_unbound(
    tmp_path,
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, backend = make_app(tmp_path, preferences=preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?", "h")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        await pilot.press("j", "j", "j", "j", "j", "enter", "b")

        assert "b = Bury" in str(settings.query_one("#settings-footer").render())
        assert app.review_controls == ReviewControls.defaults()

        await pilot.press("n")
        assert app.review_controls == ReviewControls.defaults()

        await pilot.press("enter", "b", "y")

        assert app.review_controls.binding(ReviewAction.UNDO) == "b"
        assert app.review_controls.binding(ReviewAction.BURY) is None
        rows = settings.query_one("#settings-controls").children
        assert str(rows[5].query_one(".control-binding").render()) == "b"
        assert str(rows[6].query_one(".control-binding").render()) == "unbound"

        await pilot.press("escape", "b")
        assert isinstance(app.screen, OperationStatusPill)
        assert backend.undo_calls == 1
        assert backend.operations == []


@pytest.mark.asyncio
async def test_backspace_restores_selected_control_default_immediately(tmp_path) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    customized = ReviewControls.defaults().with_binding(ReviewAction.UNDO, "z")
    preferences.set_review_controls(profile, customized)
    app, backend = make_app(tmp_path, preferences=preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?", "h", "j", "j", "j", "j", "j")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        await pilot.press("backspace")

        assert app.review_controls.binding(ReviewAction.UNDO) == "u"
        assert preferences.review_controls(profile).binding(ReviewAction.UNDO) == "u"

        await pilot.press("escape", "enter", "3", "z")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert backend.undo_calls == 0
        await pilot.press("u")
        assert isinstance(app.screen, OperationStatusPill)
        assert backend.undo_calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fixed_key", ["j", "space"])
async def test_capture_rejects_fixed_navigation_and_escape_cancels_it(
    tmp_path, fixed_key
) -> None:
    app, _ = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press(
            "enter", "?", "h", "j", "j", "j", "j", "j", "enter", fixed_key
        )
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        assert str(settings.query_one("#settings-footer").render()) == (
            f"[fixed] {fixed_key} stays navigation"
        )
        assert app.review_controls == ReviewControls.defaults()

        await pilot.press("escape")
        assert app.screen is settings
        assert str(settings.query_one("#settings-footer").render()) == (
            "j/k · enter/space · bs default · esc"
        )

        await pilot.press("escape")
        assert isinstance(app.screen, ReviewScreen)


@pytest.mark.asyncio
async def test_failed_control_write_preserves_the_active_mapping(
    tmp_path, monkeypatch
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    original = ReviewControls.defaults().with_binding(ReviewAction.UNDO, "z")
    preferences.set_review_controls(profile, original)
    app, _ = make_app(tmp_path, preferences=preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?", "h", "j", "j", "j", "j", "j", "enter")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)

        def fail_replace(_source, _destination):
            raise OSError("disk unavailable")

        monkeypatch.setattr(Path, "replace", fail_replace)
        await pilot.press("m")

        assert str(settings.query_one("#settings-footer").render()) == (
            "[err] controls not saved"
        )
        assert app.review_controls == original
        assert preferences.review_controls(profile) == original
        undo_row = settings.query_one("#settings-controls").children[5]
        assert str(undo_row.query_one(".control-binding").render()) == "z"


@pytest.mark.asyncio
async def test_jk_select_folded_rows_and_space_expands_only_the_selected_one(
    tmp_path,
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    content = japanese_card()
    preferences.set_mode(
        content.identity, "back:heading:mnemonic", SectionMode.FOLD
    )
    preferences.set_mode(
        content.identity, "back:heading:examples", SectionMode.FOLD
    )
    app, _ = make_app(tmp_path, content, preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert "› Mnemonic" in rendered_text(review)
        assert "▸ Examples" in rendered_text(review)

        await pilot.press("j")
        assert "▸ Mnemonic" in rendered_text(review)
        assert "› Examples" in rendered_text(review)

        await pilot.press("space")
        flow = rendered_text(review)
        assert "Flowers laid upon a grave." not in flow
        assert "▾ Examples\n葬式 — funeral" in flow
        assert preferences.mode(
            content.identity, "back:heading:examples"
        ) is SectionMode.FOLD


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "rating"), (("1", 1), ("2", 2), ("3", 3), ("4", 4)))
async def test_number_keys_rate_only_after_reveal(tmp_path, key, rating) -> None:
    app, backend = make_app(tmp_path)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        await pilot.press(key)
        assert backend.rating is None

        await pilot.press("enter")
        await pilot.press(key)
        assert backend.rating == rating


@pytest.mark.asyncio
async def test_typed_answer_marker_uses_safe_reveal_without_inventing_an_answer(
    tmp_path,
) -> None:
    content = RawCardContent(
        CardTemplateIdentity(55, "Typed", 0, "Type answer"),
        'Capital of France? <input id="typeans" type="text">',
        "<hr id=answer>Paris",
    )
    app, backend = make_app(tmp_path, content)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert "[type answer]" not in rendered_text(review)
        assert "Capital of France?" in rendered_text(review)
        assert "Paris" not in rendered_text(review)
        assert len(review.query(Input)) == 0

        await pilot.press("enter")
        assert "Paris" in rendered_text(review)
        await pilot.press("enter")
        assert backend.rating == 3


@pytest.mark.asyncio
async def test_settings_are_hidden_until_requested(tmp_path) -> None:
    app, _ = make_app(tmp_path)

    async with app.run_test(size=(70, 20)) as pilot:
        assert isinstance(app.screen, DeckScreen)
        await pilot.press("?")
        assert isinstance(app.screen, SettingsScreen)
        await pilot.press("escape")
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
async def test_deck_settings_exposes_controls_and_explains_sections_scope(
    tmp_path,
) -> None:
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, _ = make_app(tmp_path, preferences=preferences)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("?")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        assert settings.tab == "help"

        await pilot.press("l")
        assert settings.tab == "controls"
        assert settings.query_one("#settings-controls").display is True

        await pilot.press("l")
        assert settings.tab == "sections"
        empty = settings.query_one("#settings-sections-empty")
        assert empty.display is True
        assert str(empty.render()) == "review a card to configure its sections"

        await pilot.press("h", "j", "j", "j", "j", "j", "enter", "z")
        assert app.review_controls.binding(ReviewAction.UNDO) == "z"
        assert preferences.review_controls(app.profile).binding(ReviewAction.UNDO) == "z"

        await pilot.press("?")
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
async def test_settings_help_is_full_screen_scrollable_and_tiny_pane_safe(tmp_path) -> None:
    app, _ = make_app(tmp_path)

    async with app.run_test(size=(20, 6)) as pilot:
        await pilot.press("?")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        assert settings.query_one("#settings-layout").region.size == settings.size
        assert settings.query_one("#settings-header").region == (0, 0, 20, 1)
        assert str(settings.query_one("#settings-header").render()) == "settings"
        assert settings.query_one("#settings-tabs").region == (0, 1, 20, 1)
        assert settings.query_one("#settings-help").region == (0, 2, 20, 3)
        assert settings.query_one(".surface-footer").region == (0, 5, 20, 1)
        scroll = settings.query_one("#settings-help")
        assert scroll.max_scroll_y > 0
        await pilot.press("G")
        assert scroll.scroll_y == scroll.max_scroll_y
        await pilot.press("g")
        assert scroll.scroll_y == 0
        await pilot.press("?")
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
async def test_help_lists_the_review_card_operations(tmp_path) -> None:
    app, _ = make_app(tmp_path)

    async with app.run_test(size=(40, 10)) as pilot:
        await pilot.press("?")
        help_text = str(app.screen.query_one("#settings-help Static").render())
        assert "u        undo" in help_text
        assert "b        bury" in help_text
        assert "x        suspend" in help_text
        assert "f        flag" in help_text


class FailingBackend(FakeBackend):
    def open(self) -> None:
        raise BackendError("Close Anki Desktop before starting repetui.")


class CountsChangeWhenReopenedBackend(FakeBackend):
    """Expose fresh deck counts after the close/sync/reopen lifecycle."""

    def __init__(self) -> None:
        super().__init__(
            decks=[Deck(1, "Japanese", 0, DueCounts(0, 0, 1))],
            counts=DueCounts(0, 0, 1),
        )
        self.open_calls = 0

    def open(self) -> None:
        self.open_calls += 1
        super().open()
        if self.open_calls > 1:
            self._decks = [Deck(1, "Japanese", 0, DueCounts(0, 0, 0))]


class ReviewEmptiesWhenReopenedBackend(FakeBackend):
    """Make an active review empty only after a sync reopen."""

    def __init__(self) -> None:
        super().__init__(counts=DueCounts(0, 0, 1))
        self.open_calls = 0

    def open(self) -> None:
        self.open_calls += 1
        super().open()
        if self.open_calls > 1:
            self.card_available = False


class ClosedAwareBackend(FakeBackend):
    """Reject collection reads while a held sync owns the closed backend."""

    def __init__(self) -> None:
        super().__init__()
        self.closed_count_calls = 0

    def counts(self) -> DueCounts:
        if not self.is_open:
            self.closed_count_calls += 1
            raise BackendError("The Anki collection is not open.")
        return super().counts()


def make_held_sync_app(
    tmp_path: Path, started: Event, release: Event
) -> tuple[RepetuiApp, ClosedAwareBackend]:
    def held_sync(_profile: ProfilePaths) -> SyncOutcome:
        started.set()
        release.wait(timeout=3)
        return SyncOutcome(SyncStatus.SYNCED)

    backend = ClosedAwareBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
        syncer=held_sync,
    )
    return app, backend


@pytest.mark.asyncio
async def test_rating_feedback_expiry_does_not_read_closed_backend_during_sync(
    tmp_path,
) -> None:
    started = Event()
    release = Event()
    app, backend = make_held_sync_app(tmp_path, started, release)

    async with app.run_test(size=(40, 6)) as pilot:
        try:
            await pilot.press("enter", "enter", "3")
            review = app.screen
            assert isinstance(review, ReviewScreen)
            frozen_content = str(review.query_one("#card").render())
            frozen_actions = str(review.query_one("#review-actions").render())

            await pilot.press("s")
            assert started.wait(timeout=1)
            assert backend.is_open is False

            await pilot.pause(1.05)

            assert isinstance(app.screen, SyncPopup)
            assert backend.closed_count_calls == 0
            assert str(review.query_one("#card").render()) == frozen_content
            assert str(review.query_one("#review-actions").render()) == frozen_actions
        finally:
            release.set()
            await pilot.pause(1.2)


@pytest.mark.asyncio
async def test_resize_does_not_read_closed_review_backend_during_sync(
    tmp_path,
) -> None:
    started = Event()
    release = Event()
    app, backend = make_held_sync_app(tmp_path, started, release)

    async with app.run_test(size=(40, 6)) as pilot:
        try:
            await pilot.press("enter", "s")
            assert started.wait(timeout=1)
            assert backend.is_open is False

            await pilot.resize_terminal(41, 6)
            await pilot.pause()

            assert isinstance(app.screen, SyncPopup)
            assert backend.closed_count_calls == 0
        finally:
            release.set()
            await pilot.pause(1.2)


@pytest.mark.asyncio
async def test_sync_removing_active_deck_returns_to_refreshed_decks(tmp_path) -> None:
    def replace_decks(_profile):
        backend._decks = [Deck(2, "Replacement", 0, DueCounts(0, 0, 1))]
        return SyncOutcome(SyncStatus.SYNCED)

    app, backend = make_app(tmp_path, syncer=replace_decks)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "s")
        await pilot.pause(1.2)
        assert isinstance(app.screen, DeckScreen)
        assert not app.syncing
        assert [item.deck.id for item in app.screen.query(DeckItem)] == [2]
        await pilot.press("enter")
        assert isinstance(app.screen, ReviewScreen)
        assert app.screen.deck.id == 2


@pytest.mark.asyncio
async def test_review_refreshes_once_after_held_sync_popup_closes(tmp_path) -> None:
    started = Event()
    release = Event()
    app, backend = make_held_sync_app(tmp_path, started, release)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert backend.begun_deck_ids == [1]

        await pilot.press("s")
        assert started.wait(timeout=1)
        assert backend.is_open is False
        assert backend.begun_deck_ids == [1]

        release.set()
        await pilot.pause(1.2)

        assert app.screen is review
        assert backend.is_open is True
        assert backend.begun_deck_ids == [1, 1]


@pytest.mark.asyncio
async def test_failed_deck_read_after_sync_reopen_is_retryable_without_crashing(tmp_path) -> None:
    def sync(_profile: ProfilePaths) -> SyncOutcome:
        backend.fail_deck_reads = True
        return SyncOutcome(SyncStatus.SYNCED)

    app, backend = make_app(tmp_path, syncer=sync)
    backend.fail_deck_reads = False
    original_decks = backend.decks

    def decks() -> list[Deck]:
        if backend.fail_deck_reads:
            raise BackendError("private post-sync deck read failure")
        return original_decks()

    backend.decks = decks
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("s")
        await pilot.pause(1.2)

        assert type(app.screen).__name__ == "RefreshRecoveryScreen"
        assert backend.is_open is True
        assert app.syncing is False
        assert "could not refresh" in app.screen.message.lower()
        assert "private" not in app.screen.message

        await pilot.press("r")
        assert type(app.screen).__name__ == "RefreshRecoveryScreen"

        backend.fail_deck_reads = False
        await pilot.press("r")
        assert isinstance(app.screen, DeckScreen)
        assert [item.deck.id for item in app.screen.query(DeckItem)] == [1]


@pytest.mark.asyncio
async def test_startup_error_is_a_plain_full_screen_surface(tmp_path) -> None:
    backend = FailingBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(backend, profile, JsonPreferences(tmp_path / "prefs.json"))

    async with app.run_test(size=(20, 6)):
        screen = app.screen
        assert isinstance(screen, ErrorScreen)
        assert screen.query_one("#error-layout").region.size == screen.size
        assert screen.query_one("#error-header").region == (0, 0, 20, 1)
        assert screen.query_one("#error-scroll").region == (0, 1, 20, 4)
        assert screen.query_one(".surface-footer").region == (0, 5, 20, 1)
        assert "unable to start" in str(screen.query_one("#error-header").render())
        assert "Close Anki Desktop" in str(
            screen.query_one("#error-scroll Static").render()
        )
        assert len(screen.query("#error-box")) == 0
        assert len(screen.query("#error-logo")) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("from_review", [False, True])
async def test_sync_opens_the_same_centered_one_line_popup_from_decks_and_review(
    tmp_path,
    from_review,
    monkeypatch,
) -> None:
    started = Event()
    release = Event()

    def fake_sync(profile: ProfilePaths) -> SyncOutcome:
        assert profile.name == "test"
        started.set()
        release.wait(timeout=2)
        return SyncOutcome(SyncStatus.SYNCED)

    app, backend = make_app(tmp_path, syncer=fake_sync)
    notifications = []
    monkeypatch.setattr(
        app,
        "notify",
        lambda *args, **kwargs: notifications.append((args, kwargs)),
    )
    async with app.run_test(size=(40, 6)) as pilot:
        try:
            if from_review:
                await pilot.press("enter")
                assert isinstance(app.screen, ReviewScreen)

            origin = app.screen
            await pilot.press("s")
            assert started.wait(timeout=1)
            await pilot.pause()

            popup = app.screen
            assert isinstance(popup, SyncPopup)
            assert app.screen_stack[-2] is origin
            surface = popup.query_one("#sync-popup")
            assert str(surface.render()) in {
                "[|] syncing...",
                "[/] syncing...",
                "[-] syncing...",
                "[\\] syncing...",
            }
            assert surface.region.height == 1
            assert surface.region.y == 2
            assert surface.region.x >= 1
            assert surface.region.right <= popup.size.width - 1
            assert popup.styles.background.a == 0
            assert backend.is_open is False
            assert notifications == []
        finally:
            release.set()
            await pilot.pause(1.2)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome_status", "visible_message"),
    [
        (SyncStatus.SYNCED, "[ok] synced"),
        (SyncStatus.UP_TO_DATE, "[ok] up to date"),
    ],
)
async def test_sync_completion_replaces_progress_then_dismisses_after_one_second(
    tmp_path,
    outcome_status,
    visible_message,
) -> None:
    app, backend = make_app(
        tmp_path,
        syncer=lambda _profile: SyncOutcome(outcome_status),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        origin = app.screen
        await pilot.press("s")
        await pilot.pause(0.1)

        popup = app.screen
        assert isinstance(popup, SyncPopup)
        assert str(popup.query_one("#sync-popup").render()) == visible_message
        assert backend.is_open is True
        await pilot.pause(0.75)
        assert app.screen is popup
        await pilot.pause(0.3)
        assert app.screen is origin
        assert app.syncing is False


@pytest.mark.asyncio
async def test_sync_keeps_background_frozen_until_popup_closes(tmp_path) -> None:
    started = Event()
    release = Event()

    def fake_sync(_profile: ProfilePaths) -> SyncOutcome:
        started.set()
        release.wait(timeout=2)
        return SyncOutcome(SyncStatus.SYNCED)

    backend = CountsChangeWhenReopenedBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
        syncer=fake_sync,
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        decks = app.screen
        assert isinstance(decks, DeckScreen)
        before = str(decks.query_one(".deck-row").render())
        assert "0/0/1" in before

        await pilot.press("s")
        assert started.wait(timeout=1)
        release.set()
        await pilot.pause(0.15)

        popup = app.screen
        assert isinstance(popup, SyncPopup)
        assert str(popup.query_one("#sync-popup").render()) == "[ok] synced"
        assert str(decks.query_one(".deck-row").render()) == before

        await pilot.pause(1.0)
        assert app.screen is decks
        assert "0/0/0" in str(decks.query_one(".deck-row").render())


@pytest.mark.asyncio
async def test_sync_to_zero_never_triggers_completion_celebration(tmp_path) -> None:
    backend = ReviewEmptiesWhenReopenedBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
        syncer=lambda _profile: SyncOutcome(SyncStatus.SYNCED),
    )
    app.add_ons.set_enabled("completion-celebration", True)

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is not None

        await pilot.press("s")
        await pilot.pause(1.2)

        assert app.screen is review
        assert review.card is None
        assert backend.rating is None


@pytest.mark.asyncio
async def test_completed_review_sync_refreshes_decks_before_returning(tmp_path) -> None:
    backend = CountsChangeWhenReopenedBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
        syncer=lambda _profile: SyncOutcome(SyncStatus.SYNCED),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        decks = app.screen
        assert isinstance(decks, DeckScreen)
        assert "0/0/1" in str(decks.query_one(".deck-row").render())

        await pilot.press("enter", "enter", "3")
        review = app.screen
        assert isinstance(review, ReviewScreen)
        assert review.card is None

        await pilot.press("s")
        await pilot.pause(1.2)
        assert app.screen is review

        await pilot.press("escape")
        assert app.screen is decks
        assert "0/0/0" in str(decks.query_one(".deck-row").render())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "detail", "visible_message", "dismiss_key", "from_review"),
    [
        (
            SyncStatus.OFFLINE,
            "Network connection timed out",
            "[err] offline",
            "enter",
            False,
        ),
        (
            SyncStatus.AUTH_REQUIRED,
            "Open Anki Desktop and complete one sync before using repetui sync.",
            "[err] sign in through Anki",
            "escape",
            False,
        ),
        (
            SyncStatus.COLLECTION_UNAVAILABLE,
            "Collection database is locked",
            "[err] collection unavailable",
            "enter",
            False,
        ),
        (
            SyncStatus.FAILED,
            "secret internal detail",
            "[err] sync failed",
            "escape",
            True,
        ),
    ],
)
async def test_sync_failures_use_concise_persistent_messages_and_dismiss_cleanly(
    tmp_path,
    status,
    detail,
    visible_message,
    dismiss_key,
    from_review,
) -> None:
    app, backend = make_app(
        tmp_path,
        syncer=lambda _profile: SyncOutcome(status, detail),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        if from_review:
            await pilot.press("enter")
            assert isinstance(app.screen, ReviewScreen)
        origin = app.screen
        await pilot.press("s")
        await pilot.pause(0.1)

        popup = app.screen
        assert isinstance(popup, SyncPopup)
        rendered = str(popup.query_one("#sync-popup").render())
        assert rendered == visible_message
        assert detail not in rendered
        await pilot.pause(1.05)
        assert app.screen is popup

        await pilot.press(dismiss_key)
        assert app.screen is origin
        assert app.syncing is False
        assert backend.is_open is True


class ReopenFailingBackend(FakeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.open_count = 0

    def open(self) -> None:
        self.open_count += 1
        if self.open_count > 1:
            raise BackendError("private reopen detail")
        super().open()


class CloseFailingBackend(FakeBackend):
    def __init__(self) -> None:
        super().__init__()
        self.fail_next_close = True

    def close(self) -> None:
        if self.fail_next_close:
            self.fail_next_close = False
            raise BackendError("private close detail")
        super().close()


@pytest.mark.asyncio
async def test_collection_close_failure_becomes_dismissible_without_running_sync(
    tmp_path,
) -> None:
    backend = CloseFailingBackend()
    calls = []
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
        lambda sync_profile: calls.append(sync_profile),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        origin = app.screen
        await pilot.press("s")
        await pilot.pause(0.1)

        assert isinstance(app.screen, SyncPopup)
        assert str(app.screen.query_one("#sync-popup").render()) == (
            "[err] collection unavailable"
        )
        assert calls == []
        assert backend.is_open is True

        await pilot.press("escape")
        assert app.screen is origin
        assert app.syncing is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", [SyncStatus.OFFLINE, SyncStatus.FULL_SYNC_REQUIRED, SyncStatus.SYNCED]
)
async def test_collection_reopen_failure_routes_to_fatal_surface_after_dismissal(
    tmp_path, status,
) -> None:
    backend = ReopenFailingBackend()
    profile = ProfilePaths(Path("/tmp"), "test", Path("/tmp/collection.anki2"))
    app = RepetuiApp(
        backend,
        profile,
        JsonPreferences(tmp_path / "preferences.json"),
        lambda _profile: SyncOutcome(status, "sync problem"),
    )

    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("s")
        await pilot.pause(0.1)

        popup = app.screen
        assert isinstance(popup, SyncPopup)
        assert str(popup.query_one("#sync-popup").render()) == ("[err] collection unavailable")
        assert "private reopen detail" not in str(popup.query_one("#sync-popup").render())
        assert backend.is_open is False

        await pilot.press("enter")
        assert isinstance(app.screen, ErrorScreen)
        assert "private reopen detail" in str(app.screen.query_one("#error-scroll Static").render())
        assert app.syncing is False


@pytest.mark.asyncio
async def test_sync_popup_blocks_review_navigation_rating_repeat_sync_help_and_quit(
    tmp_path,
) -> None:
    started = Event()
    release = Event()
    calls = 0

    def fake_sync(_profile: ProfilePaths) -> SyncOutcome:
        nonlocal calls
        calls += 1
        started.set()
        release.wait(timeout=2)
        return SyncOutcome(SyncStatus.SYNCED)

    app, backend = make_app(tmp_path, syncer=fake_sync)
    async with app.run_test(size=(40, 6)) as pilot:
        try:
            await pilot.press("enter")
            review = app.screen
            assert isinstance(review, ReviewScreen)
            assert review.revealed is False

            await pilot.press("s")
            assert started.wait(timeout=1)
            await pilot.press(
                "enter",
                "space",
                "1",
                "4",
                "j",
                "k",
                "g",
                "G",
                "escape",
                "s",
                "?",
                "q",
            )

            popup = app.screen
            assert isinstance(popup, SyncPopup)
            assert calls == 1
            assert review.revealed is False
            assert backend.rating is None

            release.set()
            await pilot.pause(0.1)
            assert app.screen is popup
            assert str(popup.query_one("#sync-popup").render()) == "[ok] synced"
            await pilot.press("enter", "3", "escape")
            await pilot.pause(1.0)

            assert app.screen is review
            assert review.revealed is False
            assert backend.rating is None
        finally:
            release.set()


@pytest.mark.asyncio
async def test_sync_spinner_sequence_recenters_and_stays_one_row_in_tiny_panes(
    tmp_path,
    monkeypatch,
) -> None:
    started = Event()
    release = Event()
    monkeypatch.setattr(SyncPopup, "SPINNER_INTERVAL", 60.0)

    def fake_sync(_profile: ProfilePaths) -> SyncOutcome:
        started.set()
        release.wait(timeout=2)
        return SyncOutcome(SyncStatus.SYNCED)

    app, _ = make_app(tmp_path, syncer=fake_sync)
    async with app.run_test(size=(40, 6)) as pilot:
        try:
            await pilot.press("s")
            assert started.wait(timeout=1)
            popup = app.screen
            assert isinstance(popup, SyncPopup)
            surface = popup.query_one("#sync-popup")

            frames = []
            for _ in range(4):
                popup.advance_spinner()
                frames.append(str(surface.render()))
            assert frames == [
                "[/] syncing...",
                "[-] syncing...",
                "[\\] syncing...",
                "[|] syncing...",
            ]

            await pilot.resize_terminal(20, 6)
            assert surface.region.height == 1
            assert surface.region.x == (20 - surface.region.width) // 2

            await pilot.resize_terminal(7, 6)
            assert surface.region == (1, 2, 5, 1)

            await pilot.resize_terminal(6, 6)
            assert surface.region == (1, 2, 4, 1)

            await pilot.resize_terminal(5, 6)
            assert surface.region == (1, 2, 3, 1)

            await pilot.resize_terminal(4, 4)
            assert surface.region.height == 1
            assert surface.region.width == 3
            assert str(surface.render()).startswith("[|]")
        finally:
            release.set()
            await pilot.pause(1.2)


@pytest.mark.asyncio
async def test_app_shutdown_during_sync_does_not_hang_or_reopen_collection(
    tmp_path,
) -> None:
    started = Event()
    release = Event()

    def slow_sync(_profile: ProfilePaths) -> SyncOutcome:
        started.set()
        release.wait(timeout=2)
        return SyncOutcome(SyncStatus.SYNCED)

    app, backend = make_app(tmp_path, syncer=slow_sync)
    try:
        async with app.run_test(size=(40, 6)) as pilot:
            await pilot.press("s")
            assert started.wait(timeout=1)
            assert isinstance(app.screen, SyncPopup)
            assert backend.is_open is False
    finally:
        release.set()

    await asyncio.sleep(0.1)
    assert backend.is_open is False


@pytest.mark.asyncio
async def test_failed_sync_reopens_collection_and_clears_busy_state(tmp_path) -> None:
    def fail_sync(_profile: ProfilePaths) -> SyncOutcome:
        raise RuntimeError("offline")

    app, backend = make_app(tmp_path, syncer=fail_sync)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("s")
        await pilot.pause(0.1)

        assert backend.is_open is True
        assert isinstance(app.screen, SyncPopup)
        assert str(app.screen.query_one("#sync-popup").render()) == "[err] offline"
        await pilot.press("enter")
        assert app.syncing is False
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
@pytest.mark.parametrize("in_review", [False, True])
async def test_full_sync_conflict_stays_visible_and_can_be_dismissed_and_retried(
    tmp_path, in_review
) -> None:
    calls = []

    def conflict(profile):
        calls.append(profile)
        return SyncOutcome(SyncStatus.FULL_SYNC_REQUIRED)

    app, backend = make_app(tmp_path, syncer=conflict)
    async with app.run_test(size=(40, 6)) as pilot:
        if in_review:
            await pilot.press("enter")
        origin = app.screen
        await pilot.press("s")
        await pilot.pause(1.2)

        assert isinstance(app.screen, SyncPopup)
        surface = app.screen.query_one("#sync-recovery")
        assert surface.display
        message = str(surface.query_one(Static).render())
        assert "Cards were not synced" in message
        assert "d: download" in message
        assert "u: upload" in message
        assert "replaces one side" in message
        assert "Esc/Enter: back" in message
        assert surface.region.height <= 6
        assert surface.virtual_size.height <= surface.size.height
        assert backend.is_open
        assert not app.screen.query_one("#sync-popup").display

        await pilot.resize_terminal(20, 4)
        assert surface.region.width <= 20
        assert surface.region.height <= 4
        assert surface.max_scroll_y > 0
        await pilot.press("end")
        await pilot.pause()
        assert surface.scroll_y == surface.max_scroll_y
        await pilot.resize_terminal(40, 6)

        await pilot.press("enter")
        assert app.screen is origin
        assert not app.syncing
        await pilot.press("s")
        await pilot.pause(0.1)
        assert len(calls) == 2
        await pilot.press("escape")
        assert app.screen is origin
        assert backend.rating is None


@pytest.mark.asyncio
@pytest.mark.parametrize("direction", list(FullSyncDirection))
async def test_full_sync_requires_exact_typed_confirmation(tmp_path, direction):
    calls = []

    def resolve(profile, selected):
        assert not backend.is_open
        calls.append((profile, selected))
        return SyncOutcome(SyncStatus.SYNCED)

    app, backend = make_app(
        tmp_path, syncer=lambda _: SyncOutcome(SyncStatus.FULL_SYNC_REQUIRED),
        full_syncer=resolve,
    )
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("s")
        await pilot.pause(0.1)
        await pilot.press(direction.value[0])
        text = str(app.screen.query_one("#sync-recovery Static").render())
        assert "Profile: test" in text
        assert "LOCAL" in text if direction is FullSyncDirection.DOWNLOAD else "WEB" in text
        confirm = app.screen.query_one("#sync-confirm", Input)
        assert confirm.has_focus
        assert confirm.region.bottom <= 6
        await pilot.resize_terminal(20, 4)
        await pilot.pause()
        assert confirm.region.bottom <= 4
        await pilot.resize_terminal(40, 6)
        await pilot.press("enter")
        assert not calls
        confirm.value = "yes"
        await pilot.press("enter")
        assert not calls
        confirm.value = direction.value.upper()
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert calls == [(app.profile, direction)]
        assert backend.is_open
        assert str(app.screen.query_one("#sync-popup").render()) == "[ok] synced"
        await pilot.pause(1.1)
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
async def test_cancel_full_sync_confirmation_never_transfers(tmp_path):
    calls = []
    app, _ = make_app(
        tmp_path, syncer=lambda _: SyncOutcome(SyncStatus.FULL_SYNC_REQUIRED),
        full_syncer=lambda *args: calls.append(args),
    )
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("s")
        await pilot.pause(0.1)
        await pilot.press("u", "escape")
        assert isinstance(app.screen, DeckScreen)
        assert not calls
        assert not app.syncing


@pytest.mark.asyncio
async def test_failed_backup_can_be_dismissed_and_retried_with_fresh_confirmation(tmp_path):
    calls = []

    def fail_backup(profile, direction):
        calls.append(direction)
        return SyncOutcome(SyncStatus.BACKUP_FAILED)

    app, backend = make_app(
        tmp_path, syncer=lambda _: SyncOutcome(SyncStatus.FULL_SYNC_REQUIRED),
        full_syncer=fail_backup,
    )
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("s")
        await pilot.pause(0.1)
        await pilot.press("d")
        app.screen.query_one("#sync-confirm", Input).value = "DOWNLOAD"
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert "backup failed" in str(app.screen.query_one("#sync-popup").render())
        assert backend.is_open
        await pilot.press("escape", "s")
        await pilot.pause(0.1)
        await pilot.press("d")
        assert app.screen.query_one("#sync-confirm", Input).value == ""
        await pilot.press("escape")
        assert calls == [FullSyncDirection.DOWNLOAD]


class BusyStartupBackend(FakeBackend):
    busy = True

    def open(self):
        if self.busy:
            raise CollectionInUseError("Collection is in use.")
        super().open()


def startup_recovery_app(tmp_path):
    backend = BusyStartupBackend()
    profile = ProfilePaths(tmp_path, "test", tmp_path / "collection.anki2")
    return RepetuiApp(backend, profile, JsonPreferences(tmp_path / "prefs.json")), backend


@pytest.mark.asyncio
async def test_unknown_startup_owner_allows_manual_retry(tmp_path, monkeypatch):
    monkeypatch.setattr("repetui.app.find_owner", lambda _: None)
    app, backend = startup_recovery_app(tmp_path)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, StartupRecoveryScreen)
        assert "cannot be verified" in str(app.screen.query_one("#recovery-message").render())
        await pilot.press("c", "f")
        assert not app.screen.query_one("#force-confirm").display
        backend.busy = False
        await pilot.press("r")
        await pilot.pause()
        assert isinstance(app.screen, DeckScreen)
        assert backend.is_open


@pytest.mark.asyncio
async def test_close_verified_owner_then_retry_opens_once(tmp_path, monkeypatch):
    owner = CollectionOwner(123, "start", "repetui", "/python", ("repetui",))
    monkeypatch.setattr("repetui.app.find_owner", lambda _: owner)
    app, backend = startup_recovery_app(tmp_path)
    calls = []

    def close(path, selected):
        calls.append(selected)
        backend.busy = False
        return True

    monkeypatch.setattr("repetui.app.request_close", close)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        await pilot.press("c", "c", "r")
        await pilot.pause()
        assert calls == [owner]
        assert isinstance(app.screen, DeckScreen)
        assert len([screen for screen in app.screen_stack if isinstance(screen, DeckScreen)]) == 1


@pytest.mark.asyncio
async def test_unavailable_macos_owner_explains_manual_close(tmp_path, monkeypatch):
    owner = CollectionOwner(123, "start", "repetui", "/python", ("repetui",))
    monkeypatch.setattr("repetui.app.find_owner", lambda _: owner)
    monkeypatch.setattr("repetui.app.request_close", lambda *_: False)
    monkeypatch.delattr("repetui.app.os.pidfd_open", raising=False)
    app, _ = startup_recovery_app(tmp_path)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        await pilot.press("c")
        await pilot.pause()
        message = str(app.screen.query_one("#recovery-message").render())
        assert "older" in message and "busy" in message
        assert "manually" in message and "press r" in message
        assert not app.screen.query_one("#force-confirm").display


@pytest.mark.asyncio
async def test_force_close_requires_separate_exact_confirmation(tmp_path, monkeypatch):
    monkeypatch.setattr("repetui.app.os.pidfd_open", lambda *_: None, raising=False)
    owner = CollectionOwner(123, "start", "Anki Desktop", "/anki", ("anki",))
    monkeypatch.setattr("repetui.app.find_owner", lambda _: owner)
    monkeypatch.setattr("repetui.app.request_close", lambda *_: False)
    app, backend = startup_recovery_app(tmp_path)
    calls = []

    def force(path, selected):
        calls.append(selected)
        backend.busy = False
        return True

    monkeypatch.setattr("repetui.app.force_close", force)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        await pilot.press("f")
        assert not app.screen.query_one("#force-confirm").display
        await pilot.press("c", "f")
        field = app.screen.query_one("#force-confirm", Input)
        assert field.display
        assert "PID 123" in str(app.screen.query_one("#recovery-message").render())
        field.value = "yes"
        await pilot.press("enter", "escape")
        assert not calls
        await pilot.press("f")
        assert field.value == ""
        await pilot.resize_terminal(20, 4)
        await pilot.pause()
        assert field.region.bottom <= 4
        field.value = "FORCE"
        await pilot.press("enter")
        await pilot.pause()
        assert calls == [owner]
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
async def test_startup_close_timeout_is_recoverable_and_cancel_does_not_force(
    tmp_path, monkeypatch
):
    owner = CollectionOwner(123, "start", "repetui", "/python", ("repetui",))
    monkeypatch.setattr("repetui.app.find_owner", lambda _: owner)
    monkeypatch.setattr("repetui.app.request_close", lambda *_: True)
    calls = []
    monkeypatch.setattr("repetui.app.force_close", lambda *args: calls.append(args))
    app, _ = startup_recovery_app(tmp_path)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.pause()
        await pilot.press("c", "c")
        await pilot.pause(3.5)
        assert "Still in use" in str(app.screen.query_one("#recovery-message").render())
        await pilot.press("f", "escape")
        assert not calls
        await pilot.press("c", "escape")
        await pilot.pause(0.3)
        assert isinstance(app.screen, StartupRecoveryScreen)
        assert not calls


@pytest.mark.asyncio
async def test_media_progress_can_be_dismissed_for_review_and_reopened_at_40x6(
    tmp_path, monkeypatch
):
    app, backend = make_app(tmp_path, syncer=lambda _: SyncOutcome(
        SyncStatus.SYNCED, media_endpoint="http://fixture.invalid/"
    ))
    created = []

    class HeldMediaTask:
        snapshot = MediaSyncSnapshot(MediaSyncStatus.STARTING)
        cancelled = False

        def __init__(self, report):
            self.report = report

        @property
        def active(self):
            return self.snapshot.active

        def start(self):
            self.snapshot = MediaSyncSnapshot(
                MediaSyncStatus.ACTIVE, added="Added: 0↑ 12↓", checked="Checked: 50"
            )
            self.report(self, self.snapshot)

        def cancel(self):
            self.cancelled = True

    def create(profile, report, *, endpoint=None):
        assert backend.is_open
        assert endpoint == "http://fixture.invalid/"
        worker = HeldMediaTask(report)
        created.append(worker)
        return worker

    monkeypatch.setattr(backend, "media_sync_task", create)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "s")
        await pilot.pause(1.2)
        assert type(app.screen).__name__ == "MediaProgressScreen"
        assert len(created) == 1
        assert app.syncing is False
        assert "Added: 0↑ 12↓" in str(app.screen.query_one("#media-progress", Static).render())
        assert "Added: Added:" not in str(app.screen.query_one("#media-progress", Static).render())
        assert app.screen.query_one("#media-footer").region.bottom <= 6
        await pilot.resize_terminal(20, 4)
        assert app.screen.query_one("#media-footer").region.bottom <= 4
        await pilot.resize_terminal(40, 6)
        await pilot.press("escape")
        assert isinstance(app.screen, ReviewScreen)
        assert "question" in rendered_text(app.screen)
        assert not app.screen.revealed
        assert created[0].active
        await pilot.press("enter")
        assert app.screen.revealed
        await pilot.press("s")
        assert type(app.screen).__name__ == "MediaProgressScreen"
        assert len(created) == 1
        await pilot.press("enter")
        assert isinstance(app.screen, ReviewScreen)
        assert app.screen.revealed
        await pilot.press("3")
        assert backend.rating == 3
    assert created[0].cancelled


class ControlledMediaTask:
    def __init__(self, report):
        self.report = report
        self.snapshot = MediaSyncSnapshot(MediaSyncStatus.STARTING)
        self.cancelled = False

    def emit(self, status, **values):
        self.snapshot = MediaSyncSnapshot(status, **values)
        self.report(self, self.snapshot)

    def start(self):
        self.emit(MediaSyncStatus.ACTIVE)

    def cancel(self):
        self.cancelled = True


def controlled_media(backend, monkeypatch):
    created = []

    def create(profile, report, *, endpoint=None):
        worker = ControlledMediaTask(report)
        created.append(worker)
        return worker

    monkeypatch.setattr(backend, "media_sync_task", create)
    return created


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "added", "show_panel"), [
    (MediaSyncStatus.STARTING, "", False),
    (MediaSyncStatus.ACTIVE, "Added: 0↑ 0↓", False),
    (MediaSyncStatus.ACTIVE, "Added: 12↑ 0↓", False),
    (MediaSyncStatus.COMPLETE, "Added: 0↑ 0↓", False),
    (MediaSyncStatus.COMPLETE, "Added: 12↑ 0↓", False),
    (MediaSyncStatus.ACTIVE, "Added: 0↑ 1↓", True),
    (MediaSyncStatus.COMPLETE, "Added: 0↑ 1↓", True),
    (MediaSyncStatus.FAILED, "Added: 0↑ 0↓", True),
])
async def test_sync_only_opens_media_panel_for_downloads_or_failure_at_40x6(
    tmp_path, monkeypatch, status, added, show_panel,
):
    syncs = []
    app, backend = make_app(
        tmp_path, syncer=lambda _: syncs.append(True) or SyncOutcome(SyncStatus.SYNCED)
    )
    created = controlled_media(backend, monkeypatch)
    monkeypatch.setattr(ControlledMediaTask, "start", lambda worker: worker.emit(
        status, added=added, checked="Checked: 50", removed="Removed: 12↑ 0↓"
    ))
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        opened = []
        original_show = app._show_media_progress

        def show():
            opened.append(True)
            original_show()

        monkeypatch.setattr(app, "_show_media_progress", show)
        await pilot.press("s")
        await pilot.pause(1.2)
        assert syncs == [True] and len(created) == 1
        assert not app.syncing
        assert bool(opened) is show_panel
        if show_panel:
            assert isinstance(app.screen, MediaProgressScreen)
            assert app.screen.snapshot.status is status
            assert app.screen.query_one("#media-footer").region.bottom <= 6
            await pilot.press("escape")
        assert app.screen is review and not review.revealed
        await pilot.press("enter", "3")
        assert backend.rating == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("manual_first", [False, True])
@pytest.mark.parametrize("terminal", [MediaSyncStatus.COMPLETE, MediaSyncStatus.FAILED])
async def test_late_downloads_open_once_and_manual_progress_stays_available(
    tmp_path, monkeypatch, manual_first, terminal,
):
    app, backend = make_app(tmp_path, syncer=lambda _: SyncOutcome(SyncStatus.SYNCED))
    created = controlled_media(backend, monkeypatch)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        await pilot.press("s")
        await pilot.pause(1.2)
        assert app.screen is review
        if manual_first:
            await pilot.press("s")
            assert isinstance(app.screen, MediaProgressScreen)
            await pilot.press("escape")
        created[0].emit(MediaSyncStatus.ACTIVE, added="Added: 0↑ 1↓")
        await pilot.pause()
        if not manual_first:
            assert isinstance(app.screen, MediaProgressScreen)
            await pilot.press("escape")
        assert app.screen is review
        created[0].emit(MediaSyncStatus.ACTIVE, added="Added: 0↑ 2↓")
        await pilot.pause()
        assert app.screen is review
        await pilot.press("s")
        assert isinstance(app.screen, MediaProgressScreen)
        assert len(created) == 1
        await pilot.press("escape")
        created[0].emit(terminal, added="Added: 0↑ 2↓", failure=SyncStatus.OFFLINE)
        await pilot.pause()
        if terminal is MediaSyncStatus.FAILED:
            assert isinstance(app.screen, MediaProgressScreen)
            assert "Offline" in str(app.screen.query_one("#media-progress", Static).render())
            await pilot.press("escape")
        assert app.screen is review


@pytest.mark.asyncio
@pytest.mark.parametrize(("severity", "colour"), [
    ("information", "#e7e1d8"), ("warning", "#e8b856"), ("error", "#dc6b72"),
])
async def test_notification_preview_is_compact_centred_and_keeps_native_timeouts(
    tmp_path, severity, colour,
):
    app, _ = make_app(tmp_path)
    async with app.run_test(size=(40, 6), notifications=True) as pilot:
        decks = app.screen.query_one("#decks")
        region = decks.region
        app.screen.notify("First notice", severity=severity)
        await pilot.pause()
        first = list(app._notifications)[-1]
        assert first.timeout == 5 and first.message == "First notice"
        app.notify("Read the complete message", title="Notice", severity=severity, timeout=10)
        await pilot.pause()
        assert list(app._notifications)[-1].timeout == 10
        toasts = list(app.screen.query(Toast))
        assert len(toasts) == 1
        toast = toasts[0]
        assert "n: Read the complete message" in toast.render().plain
        assert toast.styles.color.hex.lower() == colour
        assert toast.styles.background.hex == "#293034"
        assert all(edge[0] == "" for edge in toast.styles.border)
        assert toast.region.height <= 2 and toast.region.bottom == 6
        assert abs(toast.region.x - (40 - toast.region.width) / 2) <= 1
        assert decks.region == region
        await pilot.resize_terminal(20, 4)
        assert toast.region.right <= 20 and toast.region.bottom <= 4
        await pilot.press("n")
        assert isinstance(app.screen, NotificationDetailScreen)
        assert app.screen.notification.message == "Read the complete message"
        assert app.screen.notification.title == "Notice"
        await pilot.press("escape")
        assert isinstance(app.screen, DeckScreen)


@pytest.mark.asyncio
async def test_missing_sound_preview_allows_reveal_and_rating(tmp_path):
    app, backend = make_app(tmp_path)
    async with app.run_test(size=(40, 6), notifications=True) as pilot:
        await pilot.press("enter")
        review = app.screen
        region = review.query_one("#card-scroll").region
        await pilot.press("p")
        toast = review.query_one(Toast)
        assert toast.render().plain == "n: No recorded sound on this side."
        assert toast.region.height == 1
        assert review.query_one("#card-scroll").region == region
        await pilot.press("enter")
        assert review.revealed and app.screen is review
        await pilot.press("3")
        assert backend.rating == 3


@pytest.mark.asyncio
async def test_notification_reader_scrolls_without_expiring_or_changing_review_state(tmp_path):
    content = RawCardContent(
        CardTemplateIdentity(1, "Basic", 0, "Card"), "question",
        '<hr id=answer><h2>Meaning</h2>' + '<p>answer details</p>' * 20
        + '<h2>Extra</h2><p>folded details</p>',
    )
    preferences = JsonPreferences(tmp_path / "preferences.json")
    extra = present_card(content).back.sections[-1]
    preferences.set_mode(content.identity, extra.id, SectionMode.FOLD)
    app, backend = make_app(tmp_path, content, preferences)
    async with app.run_test(size=(40, 6), notifications=True) as pilot:
        await pilot.press("enter", "enter", "space", "G")
        review = app.screen
        card = review.card
        folds = set(review.expanded_sections)
        scroll = review.query_one("#card-scroll", VerticalScroll)
        position = scroll.scroll_y
        assert folds and position > 0
        message = "Audio file missing: [long-file-name].mp3\n" + "Retry instructions.\n" * 20
        app.notify(message, title="Sound unavailable", severity="warning", timeout=1, markup=False)
        await pilot.pause()
        await pilot.press("n")
        reader = app.screen
        assert isinstance(reader, NotificationDetailScreen)
        assert reader.notification.message == message
        text = str(reader.query_one("#notification-text", Static).render())
        assert "Sound unavailable" in text and "[long-file-name].mp3" in text
        await pilot.pause(1.1)
        assert app.screen is reader
        body = reader.query_one("#notification-body", VerticalScroll)
        await pilot.press("j")
        assert body.scroll_y > 0
        await pilot.press("k")
        assert body.scroll_y == 0
        await pilot.press("enter", "1", "p", "s", "n", "question_mark")
        assert app.screen is reader and backend.rating is None
        assert review.card is card and review.revealed
        await pilot.resize_terminal(20, 4)
        assert reader.query_one("#notification-footer").region.bottom <= 4
        assert body.region.height > 0
        await pilot.resize_terminal(40, 6)
        app.notify("A newer notice", timeout=5)
        await pilot.pause()
        assert reader.notification.message == message
        assert not reader.query(Toast)
        await pilot.press("escape")
        assert app.screen is review and review.card is card and review.revealed
        assert review.expanded_sections == folds and scroll.scroll_y == position
        await pilot.press("n")
        assert app.screen.notification.message == "A newer notice"
        await pilot.press("q")
        assert app.screen is review
        await pilot.press("3")
        assert backend.rating == 3


@pytest.mark.asyncio
async def test_expired_notification_cannot_be_opened(tmp_path):
    app, _ = make_app(tmp_path)
    async with app.run_test(size=(40, 6), notifications=True) as pilot:
        screen = app.screen
        app.notify("Short-lived notice", timeout=0.1)
        await pilot.pause(0.3)
        assert not screen.query(Toast)
        await pilot.press("n")
        assert app.screen is screen and not list(app._notifications)


@pytest.mark.asyncio
async def test_notification_shortcut_yields_to_text_entry_and_existing_review_binding(tmp_path):
    preferences = JsonPreferences(tmp_path / "preferences.json")
    app, backend = make_app(tmp_path, preferences=preferences)
    controls = ReviewControls.defaults().with_binding(ReviewAction.AGAIN, "n")
    app.save_review_controls(controls)
    async with app.run_test(size=(40, 6), notifications=True) as pilot:
        await pilot.press("enter", "enter")
        review = app.screen
        field = Input(id="notification-input")
        await review.mount(field)
        field.focus()
        app.notify("A notice is visible")
        await pilot.pause()
        assert review.query_one(Toast).render().plain == "A notice is visible"
        await pilot.press("n")
        assert field.value == "n" and app.screen is review
        await field.remove()
        review.set_focus(None)
        await pilot.press("n")
        assert backend.rating == 1
        assert app.review_controls == controls


@pytest.mark.asyncio
async def test_media_failure_waits_for_notification_reader_to_close(tmp_path, monkeypatch):
    app, backend = make_app(tmp_path)
    created = controlled_media(backend, monkeypatch)
    async with app.run_test(size=(40, 6), notifications=True) as pilot:
        await pilot.press("enter")
        app._start_media_downloads()
        app.notify("Read this notice")
        await pilot.pause()
        await pilot.press("n")
        reader = app.screen
        created[0].emit(MediaSyncStatus.FAILED, failure=SyncStatus.OFFLINE)
        await pilot.pause()
        assert app.screen is reader
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, MediaProgressScreen)
        assert "Offline" in str(app.screen.query_one("#media-progress", Static).render())


@pytest.mark.asyncio
async def test_arriving_media_preserves_card_answer_folds_scroll_and_audio(tmp_path, monkeypatch):
    plays = []

    class AudioSpy:
        def __init__(self, report_error):
            pass

        def play(self, paths):
            plays.append(tuple(paths))

        def stop(self):
            pass

        async def close(self):
            pass

    monkeypatch.setattr(app_module, "CardAudioPlayer", AudioSpy)
    content = RawCardContent(
        CardTemplateIdentity(1, "Pictures", 0, "Card"),
        '<img src="arriving.png"> question',
        '<hr id=answer><h2>Meaning</h2>answer'
        '<h2>Extra</h2>' + '<p>extra detail</p>' * 20 + '<img src="secret.png">',
        front_av=(AVReference("audio", "front.wav"),),
    )
    preferences = JsonPreferences(tmp_path / "preferences.json")
    extra = present_card(content).back.sections[-1]
    preferences.set_mode(content.identity, extra.id, SectionMode.FOLD)
    app, backend = make_app(tmp_path, content, preferences)
    backend.media_path = lambda name: tmp_path / name
    created = controlled_media(backend, monkeypatch)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        card = review.card
        app._start_media_downloads()
        await pilot.pause()
        assert "[picture downloading]" in rendered_text(review)
        assert "secret.png" not in rendered_text(review)
        assert "↓" in rendered_text(review).splitlines()[0]
        assert len(plays) == 1
        refreshes = []
        original_refresh = review._refresh_view

        def refresh(**kwargs):
            refreshes.append(True)
            original_refresh(**kwargs)

        monkeypatch.setattr(review, "_refresh_view", refresh)
        Image.new("RGB", (32, 24), "red").save(tmp_path / "arriving.png")
        created[0].emit(MediaSyncStatus.ACTIVE, added="1", checked="2")
        await pilot.pause()
        assert "[picture downloading]" not in rendered_text(review)
        assert not review.revealed and review.card is card
        assert len(plays) == 1
        assert len(refreshes) == 1
        created[0].emit(MediaSyncStatus.ACTIVE, added="2", checked="3")
        await pilot.pause()
        assert len(refreshes) == 1  # progress alone must not repaint native pictures
        await pilot.press("enter", "space", "G")
        await pilot.pause()
        scroll = review.query_one("#card-scroll", VerticalScroll)
        assert scroll.scroll_y > 0
        previous_y = scroll.scroll_y
        folded = set(review.expanded_sections)
        assert folded
        play_count = len(plays)
        created[0].emit(MediaSyncStatus.COMPLETE, added="1", checked="2")
        await pilot.pause()
        assert review.card is card and review.revealed
        assert review.expanded_sections == folded
        assert scroll.scroll_y == previous_y
        assert len(plays) == play_count
        assert not app.media_downloading
        assert "[picture unavailable]" in rendered_text(review)  # missing on server


@pytest.mark.asyncio
async def test_background_media_failure_retries_only_media_and_ignores_old_reports(
    tmp_path, monkeypatch,
):
    collection_syncs = []
    app, backend = make_app(
        tmp_path, syncer=lambda _: collection_syncs.append(True) or SyncOutcome(SyncStatus.SYNCED)
    )
    created = controlled_media(backend, monkeypatch)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        app._start_media_downloads()
        await pilot.pause()
        created[0].emit(MediaSyncStatus.FAILED, added="7", failure=SyncStatus.OFFLINE)
        await pilot.pause()
        assert isinstance(app.screen, MediaProgressScreen) and not app.syncing
        assert "Offline" in str(app.screen.query_one("#media-progress", Static).render())
        await pilot.press("escape")
        assert app.screen is review
        await pilot.press("s")
        assert isinstance(app.screen, MediaProgressScreen)
        assert len(created) == 2 and not collection_syncs
        app.post_message(MediaUpdated(created[0], MediaSyncSnapshot(MediaSyncStatus.COMPLETE)))
        await pilot.pause()
        assert app.media_downloading
        assert app.screen.snapshot.status is MediaSyncStatus.ACTIVE
        created[1].emit(MediaSyncStatus.FAILED, failure=SyncStatus.AUTH_REQUIRED)
        await pilot.pause()
        assert "Sign in to Anki" in str(app.screen.query_one("#media-progress", Static).render())
        await pilot.press("escape", "enter", "3")
        assert backend.rating == 3
    assert created[1].cancelled


@pytest.mark.asyncio
async def test_download_arrives_in_image_viewer_and_refreshes_review_on_return(
    tmp_path, monkeypatch,
):
    content = RawCardContent(
        CardTemplateIdentity(1, "Pictures", 0, "Card"),
        '<img src="large.png"> question', '<hr id=answer>answer <img src="secret.png">',
    )
    app, backend = make_app(tmp_path, content)
    backend.media_path = lambda name: tmp_path / name
    created = controlled_media(backend, monkeypatch)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter")
        review = app.screen
        app._start_media_downloads()
        await pilot.pause()
        await pilot.press("v")
        viewer = app.screen
        assert isinstance(viewer, ImageDetailScreen)
        assert "[picture downloading]" in str(viewer.query_one("#image-detail-picture").render())
        Image.new("RGB", (640, 480), "red").save(tmp_path / "large.png")
        created[0].emit(MediaSyncStatus.ACTIVE, added="Added: 1")
        await pilot.pause()
        assert "[picture downloading]" not in str(
            viewer.query_one("#image-detail-picture").render()
        )
        await pilot.press("right", "down")
        scroll = viewer.query_one("#image-detail-scroll", ScrollableContainer)
        pan = scroll.scroll_x, scroll.scroll_y
        assert pan[0] > 0 and pan[1] > 0
        created[0].emit(MediaSyncStatus.COMPLETE, added="Added: 1")
        await pilot.pause()
        assert (scroll.scroll_x, scroll.scroll_y) == pan
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen is review and not review.revealed
        assert "[picture downloading]" not in rendered_text(review)
        assert "secret.png" not in rendered_text(review)


@pytest.mark.asyncio
@pytest.mark.parametrize("tab", ["controls", "sections", "add-ons", "add-on-detail"])
async def test_settings_navigation_stays_on_active_list_at_40x6(tmp_path, tab):
    app, _ = make_app(tmp_path)
    async with app.run_test(size=(40, 6)) as pilot:
        await pilot.press("enter", "?")
        settings = app.screen
        assert isinstance(settings, SettingsScreen)
        settings._show_tab("add-ons" if tab == "add-on-detail" else tab)
        await pilot.pause()
        if tab == "add-on-detail":
            await pilot.press("enter")
        view = settings.query_one(
            "#settings-add-on-detail" if tab == "add-on-detail" else f"#settings-{tab}"
        )
        await pilot.press("G")
        assert view.index == len(view.children) - 1
        await pilot.press("g")
        assert view.index == 0
        await pilot.press("j")
        assert view.index == min(1, len(view.children) - 1)
        await pilot.press("k")
        assert view.index == 0 and app.screen is settings
