"""The "Mega Man X4" tab of the client window."""
from kivy.clock import Clock
from kivy.metrics import dp
from kivy.utils import escape_markup
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.button import MDButton, MDButtonText
from kivymd.uix.gridlayout import MDGridLayout
from kivymd.uix.label import MDLabel
from kivymd.uix.scrollview import MDScrollView

GOOD, BAD, DIM = "6EE7A0", "FF8A8A", "8A93A6"


def _color(text: str, color: str) -> str:
    return f"[color={color}]{text}[/color]"


def _label() -> MDLabel:
    label = MDLabel(markup=True, adaptive_height=True)
    label.padding = [0, dp(4)]
    return label


def _button() -> tuple:
    text = MDButtonText(text="")
    return MDButton(text, style="filled"), text


class GameTab(MDScrollView):
    def __init__(self, ctx, **kwargs):
        super().__init__(do_scroll_x=False, **kwargs)
        self.ctx = ctx
        column = MDBoxLayout(orientation="vertical", adaptive_height=True, padding=dp(16), spacing=dp(10))

        self.next_step = _label()
        self.connections = _label()
        self.player = _label()
        buttons = MDBoxLayout(adaptive_height=True, spacing=dp(12))
        self.heal_button, heal_text = _button()
        heal_text.text = "Heal from EnergyLink"
        self.heal_button.bind(on_release=lambda _: ctx.command_processor(ctx)("/heal"))
        self.auto_button, self.auto_text = _button()
        self.auto_button.bind(on_release=lambda _: ctx.command_processor(ctx)("/autoheal"))
        buttons.add_widget(self.heal_button)
        buttons.add_widget(self.auto_button)
        overview = MDGridLayout(cols=2, adaptive_height=True, spacing=dp(12))
        overview.add_widget(self.connections)
        overview.add_widget(self.player)
        # one column each for stages, weapons, armor and tanks
        collection = MDGridLayout(cols=4, adaptive_height=True, spacing=dp(8))
        self.collection = []
        for _ in range(4):
            label = _label()
            self.collection.append(label)
            collection.add_widget(label)

        for widget in (self.next_step, overview, buttons, collection):
            column.add_widget(widget)
        self.add_widget(column)
        self.refresh()
        Clock.schedule_interval(self.refresh, 0.5)

    def refresh(self, *_):
        status = self.ctx.status()
        self.next_step.text = f"[size={int(dp(20))}][b]{status['next_step']}[/b][/size]"
        connections = [f"{name}:  " + _color("Connected" if ok else "Not connected", GOOD if ok else BAD)
                       for name, ok in status["connections"]]
        player = [f"{name}:  {escape_markup(value)}" for name, value in status["player"]]
        self.connections.text, self.player.text = self._same_height([connections, player])
        self.heal_button.disabled = not status["can_heal"]
        self.auto_button.disabled = not status["energy_link"]
        self.auto_text.text = "Auto-heal: On" if status["auto_heal"] else "Auto-heal: Off"
        columns = []
        for title, entries in status["collection"]:
            owned = sum(have for _, have in entries)
            columns.append([f"[b]{title}  {owned}/{len(entries)}[/b]"]
                           + [_color(name, GOOD) if have else _color(name, DIM) for name, have in entries])
        for label, text in zip(self.collection, self._same_height(columns)):
            label.text = text

    @staticmethod
    def _same_height(blocks: list) -> list:
        height = max(len(lines) for lines in blocks)
        return ["\n".join(lines + [" "] * (height - len(lines))) for lines in blocks]
