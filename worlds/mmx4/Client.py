import asyncio
import logging
import time
import uuid

import Utils
from CommonClient import ClientCommandProcessor, CommonContext, get_base_parser, gui_enabled, server_loop
from NetUtils import ClientStatus

from . import DuckStation as emu

logger = logging.getLogger("Client")

# MMX4_ARCHIPELAGO
ADDRESS_PATCH_NAME = 0x0F1740
# Items
ADDRESS_STAGE_ACCESS = 0x0F1750
ADDRESS_ARMOR_FLAGS = 0x0F1770
ADDRESS_ARMS_FLAGS = 0x0F1771
ADDRESS_MAX_HEALTH = 0x0F1772
ADDRESS_CURRENT_HEALTH = 0x141924
ADDRESS_ACTION_STATE = 0x1418CC
ADDRESS_NOVA_STRIKE_ENERGY = 0x141970
ADDRESS_LIFE_COUNT = 0x172204
ADDRESS_WEAPONS_FLAGS = 0x0F1773
ADDRESS_TANK_FLAGS = 0x0F1774
# Locations
ADDRESS_ARMOR_PICKED_UP = 0x0F1790
ADDRESS_BOSSES_DEFEATED = 0x0F17A0
ADDRESS_ITEMS_PICKED_UP = 0x0EE558
# Button Presses
ADDRESS_SELECT_PRESSED = 0x166C09
# SELECTED WEAPON
ADDRESS_WEAPON_SELECTED = 0x14195B

# DamageLink conversion: 10 shared "damage_points" = 1 MMX4 HP.
DAMAGE_LINK_POINTS_PER_HP = 10
DAMAGE_LINK_NORMAL_CAP_POINTS = 120

# EnergyLink units per 1 HP. Same rate as the Mega Man 2 and Mega Man X3 worlds.
ENERGY_LINK_EXCHANGE_RATE = 500_000_000

# Value of ADDRESS_ACTION_STATE while the player is dying.
ACTION_STATE_DEAD = 0x03

# Location ids that are awarded by boss/stage defeat flags.
# When one of these appears newly, MMX4 is entering a clear/results flow where
# current HP can briefly become 0 even though the player did not die.
DEFEATED_LOCATION_IDS = {
    14574100, 14574101, 14574104, 14574105, 14574109, 14574110,
    14574114, 14574115, 14574118, 14574119, 14574122, 14574123,
    14574125, 14574126, 14574128, 14574129, 14574133, 14574134,
    14574135, 14574136, 14574137, 14574138, 14574139, 14574140,
    14574141, 14574142, 14574143, 14574144, 14574145, 14574146,
    14574300,
}

# Received AP filler items that should feed EnergyLink.
ITEM_SMALL_ENERGY = 14575300
ITEM_LARGE_ENERGY = 14575301
ITEM_SMALL_WEAPON_ENERGY = 14575302
ITEM_LARGE_WEAPON_ENERGY = 14575303
ENERGY_LINK_PICKUP_VALUES = {
    ITEM_SMALL_ENERGY: 5,
    ITEM_LARGE_ENERGY: 20,
    ITEM_SMALL_WEAPON_ENERGY: 3,
    ITEM_LARGE_WEAPON_ENERGY: 10,
    14575304: 28,  # Extra Life filler item
    14575116: 28,  # Extra Lives Tank AP item
    14575114: 32,  # Sub Tank AP item
}

# Item-data pointers written by the MMX4 patch when in-game pickups are collected.
# These are used for EnergyLink rewards from pickup checks and re-pickups.
PICKUP_POINTER_TO_LOCATION_ID = {
    0x800F4D30: 14574200,  # Intro Stage Life Energy (1)
    0x800F4D40: 14574201,  # Intro Stage Max Life Energy (1)
    0x800F4D38: 14574202,  # Intro Stage 1 Up (1)
    0x800F52B0: 14574203,  # Web Spider Life Energy (1)
    0x800F52C0: 14574204,  # Web Spider Max Life Energy (1)
    0x800F52B8: 14574103,  # Web Spider Heart Tank
    0x800F7438: 14574106,  # Cyber Peacock Heart Tank
    0x800F7440: 14574107,  # Cyber Peacock Sub Tank
    0x800F7700: 14574205,  # Storm Owl Life Energy (1)
    0x800F7978: 14574206,  # Storm Owl Max Life Energy (1)
    0x800F76F8: 14574111,  # Storm Owl Heart Tank
    0x800F6854: 14574116,  # Magma Dragoon Heart Tank
    0x800F66B4: 14574207,
    0x800F66BC: 14574208,
    0x800F685C: 14574209,
    0x800F6C40: 14574120,  # Jet Stingray Heart Tank
    0x800F6E98: 14574121,  # Jet Stingray Sub Tank
    0x800F6EA0: 14574210,
    0x800F6320: 14574124,  # Split Mushroom Heart Tank
    0x800F6328: 14574211,
    0x800F6330: 14574212,
    0x800F7D3C: 14574127,  # Slash Beast Heart Tank
    0x800F7D44: 14574213,
    0x800F56C0: 14574214,
    0x800F56C8: 14574215,
    0x800F56B8: 14574216,
    0x800F56B0: 14574217,
    0x800F5660: 14574218,  # Frost Walrus 1 Up (1)
    0x800F5680: 14574219,
    0x800F5688: 14574220,
    0x800F5690: 14574221,
    0x800F5698: 14574222,
    0x800F56A0: 14574223,
    0x800F56A8: 14574224,
    0x800F5668: 14574225,  # Frost Walrus 1 Up (2)
    0x800F5678: 14574226,
    0x800F5868: 14574227,
    0x800F5658: 14574130,  # Frost Walrus Heart Tank
    0x800F5670: 14574131,  # Frost Walrus Extra Lives Tank
    0x800F5860: 14574132,  # Frost Walrus Weapon Tank
    0x800F86CC: 14574228,
    0x800F8564: 14574229,
    0x800F855C: 14574230,
    0x800F87E0: 14574231,
    0x800F87E8: 14574232,
    0x800F87F0: 14574233,
    0x800F87F8: 14574234,
    0x800F8910: 14574235,
    0x800F8918: 14574236,
    0x800F8920: 14574237,
}

REPEATABLE_PICKUP_ENERGY_VALUES = {
    # Small/large life energy and weapon energy pickups can be collected again, so every new pickup-log entry pays.
    14574200: 5, 14574203: 5, 14574205: 5, 14574207: 5, 14574208: 5, 14574209: 5,
    14574211: 5, 14574216: 5, 14574217: 5, 14574219: 5, 14574220: 5, 14574221: 5,
    14574222: 5, 14574223: 5, 14574224: 5, 14574228: 5, 14574232: 5, 14574233: 5, 14574237: 5,
    14574201: 20, 14574204: 20, 14574206: 20, 14574210: 20, 14574213: 20, 14574226: 20,
    14574229: 20, 14574230: 20, 14574231: 20, 14574235: 20,
    14574212: 3, 14574214: 3, 14574215: 3, 14574234: 3,
    14574227: 10, 14574236: 10,
    14574202: 28, 14574218: 28, 14574225: 28,  # 1 Ups
    14574131: 28,  # Extra Lives Tank check
}

ONCE_PICKUP_ENERGY_VALUES = {
    14574107: 32,  # Cyber Peacock Sub Tank check
    14574121: 32,  # Jet Stingray Sub Tank check
}

ITEM_ID_TO_NAME = {
    14575100: "Lightning Web",
    14575101: "Aiming Laser",
    14575102: "Double Cyclone",
    14575103: "Rising Fire",
    14575104: "Ground Hunter",
    14575105: "Soul Body",
    14575106: "Twin Slasher",
    14575107: "Frost Tower",
    14575108: "Helmet Upgrade",
    14575109: "Body Upgrade",
    14575110: "Plasma Shot Upgrade",
    14575111: "Stock Charge Upgrade",
    14575112: "Legs Upgrade",
    14575113: "Heart Tank",
    14575114: "Sub Tank",
    14575115: "Weapon Energy Tank",
    14575116: "Extra Lives Tank",
    14575200: "Web Spider Stage Access",
    14575201: "Cyber Peacock Stage Access",
    14575202: "Storm Owl Stage Access",
    14575203: "Magma Dragoon Stage Access",
    14575204: "Jet Stingray Stage Access",
    14575205: "Split Mushroom Stage Access",
    14575206: "Slash Beast Stage Access",
    14575207: "Frost Walrus Stage Access",
    14575300: "Small Energy",
    14575301: "Large Energy",
    14575302: "Small Weapon Energy",
    14575303: "Large Weapon Energy",
    14575304: "Extra Life",
    14575400: "Victory",
}

class MMX4Client:
    """The game logic: reads PlayStation RAM and talks to the server."""
    game = "Mega Man X4"
    weapon = 0

    def __init__(self) -> None:
        self.ram = "MainRAM"
        self.slot_data = {}
        self.last_hp = None
        self.damage_link_uuid = str(uuid.uuid4())
        self.ignore_next_damage = False
        self.ignore_next_death = False
        self.force_death_pending = False
        self.deathlink_suppress_outgoing_until = 0.0
        self.pending_life_reset_until = 0.0
        self.pending_life_reset_value = 0
        self.pending_damage = 0
        self.pending_damage_point_remainder = 0
        self.needs_tag_update = False
        self.needs_energy_setup = False
        self.last_energy_pool = None
        self.last_energy_status_text = ""
        self.last_energy_ui_time = 0.0
        self.energy_ui_interval = 5.0
        self.processed_energy_item_count = 0
        self.processed_energy_item_keys = set()
        self.processed_pickup_log_entries = set()
        self.energy_once_locations_paid = set()
        self.current_hp = None
        self.current_lives = None
        self.last_life_count = None
        self.deathlink_amnesty_lives = 0
        self.initial_tutorial_amnesty_applied = False
        self.extra_lives_tank_count = 0
        self.current_max_hp = 32
        self.current_energy_pool = 0
        self.was_in_level = False
        self.was_alive = False
        self.restore_lives_pending = False
        self.pickup_log_baselined = False
        self.inventory_tab = None
        self.inventory_box = None
        self.inventory_expanded = True
        self.gui_tab_attach_tried = False
        self.stage_clear_cooldown_until = 0.0
        self.last_bosses_defeated_bytes = None
        self.previous_defeated_locations_seen = set()
        self.stage_clear_suppress_until_positive_hp = False
        self.weapon = 0
        self.read_results = []
        self.hp_changed = False
        self.lives_changed = False
        self.hp_to_write = 0
        self.lives_to_write = 0

    async def validate_rom(self, memory) -> bool:
        """True while the patched game is what is loaded in this DuckStation."""
        try:
            rom_name = (await emu.read(memory, [(ADDRESS_PATCH_NAME, 0x10, self.ram)]))[0]
        except emu.RequestFailedError:
            return False
        return rom_name == b"MMX4_ARCHIPELAGO"

    def reset_game_state(self) -> None:
        """Forget what was read from a game that is no longer loaded."""
        self.was_alive = False
        self.last_hp = None
        self.last_life_count = None
        self.last_bosses_defeated_bytes = None
        self.pickup_log_baselined = False
        self.pending_damage = 0

    def on_package(self, ctx, cmd: str, args: dict) -> None:
        if cmd == "Connected":
            self.slot_data = args.get("slot_data", {}) or {}
            self.processed_energy_item_count = 0
            if self.slot_data.get("death_link", False):
                ctx.tags.add("DeathLink")

            if self.slot_data.get("damage_link", False):
                ctx.tags.add("SharedDamage")

            if self.slot_data.get("energy_link", False):
                ctx.tags.add("EnergyLink")
                self.needs_energy_setup = True

            self.needs_tag_update = True

        elif cmd == "Retrieved" and "keys" in args:
            energy_key = f"EnergyLink{ctx.team}"
            if energy_key in args.get("keys", {}):
                try:
                    self.current_energy_pool = int(args["keys"].get(energy_key, 0) or 0)
                except (TypeError, ValueError):
                    self.current_energy_pool = 0
                self._update_inventory_tab_safe(ctx)

        elif cmd == "Bounced" and "tags" in args and "data" in args:
            tags = args.get("tags", [])
            data = args.get("data", {})

            if data.get("uuid") == self.damage_link_uuid:
                return

            if "DeathLink" in tags and "DeathLink" in ctx.tags:
                # Incoming DeathLink should kill the player, but must not bounce
                # another outgoing DeathLink when the life counter changes.
                self.force_death_pending = True
                self.deathlink_suppress_outgoing_until = time.time() + 8.0
                self.pending_life_reset_value = self._deathlink_amnesty_value()
                self.pending_life_reset_until = time.time() + 8.0

            if "SharedDamage" in tags and "SharedDamage" in ctx.tags:
                # Incoming DamageLink is measured in shared-damage points.
                # 10 points converts into 1 MMX4 HP of damage. Remainders are
                # kept so several small hits can eventually cross the threshold.
                self.pending_damage += max(0, int(data.get("damage_points", 0) or 0))

    def _slot_option_enabled(self, name: str) -> bool:
        return bool((self.slot_data or {}).get(name, False))

    def _deathlink_amnesty_value(self) -> int:
        try:
            base_amnesty = max(1, min(255, int((self.slot_data or {}).get("death_link_amnesty", 3) or 3)))
        except (TypeError, ValueError):
            base_amnesty = 3

        # The Extra Lives Tank gives 2 extra safe deaths. Keep this separate
        # from the YAML base value so the option remains the starting amnesty.
        extra_tank_bonus = max(0, int(getattr(self, "extra_lives_tank_count", 0))) * 2
        return max(1, min(255, base_amnesty + extra_tank_bonus))

    async def _read_current_hp(self, ctx: "MMX4Context") -> int:
        return (await emu.read(ctx.emu, [(ADDRESS_CURRENT_HEALTH, 1, self.ram)]))[0][0]

    async def _read_life_count(self, ctx: "MMX4Context") -> int:
        return (await emu.read(ctx.emu, [(ADDRESS_LIFE_COUNT, 1, self.ram)]))[0][0]

    async def _write_life_count(self, ctx: "MMX4Context", value: int) -> None:
        await emu.write(ctx.emu, [(ADDRESS_LIFE_COUNT, [max(0, min(255, int(value)))], self.ram)])

    async def _write_current_hp(self, ctx: "MMX4Context", value: int) -> None:
        await emu.write(ctx.emu, [(ADDRESS_CURRENT_HEALTH, [max(0, min(255, int(value)))], self.ram)])

    async def _write_life_count_delayed(self, value: int) -> None:
        self.lives_changed = True
        self.lives_to_write = [max(0, min(255, int(value)))]

    async def _write_current_hp_delayed(self, value: int) -> None:
        self.hp_changed = True
        self.hp_to_write = [max(0, min(255, int(value)))]

    async def _force_player_death(self, ctx: "MMX4Context") -> None:
        # MMX4 action / animation state 0x03 is the dying/dead state.
        # This is more reliable for received DeathLink than only setting HP to 0.
        await emu.write(ctx.emu, [(ADDRESS_ACTION_STATE, [0x03], self.ram)])

    def _energy_key(self, ctx: "MMX4Context") -> str:
        return f"EnergyLink{ctx.team}"

    def _get_energy_pool(self, ctx: "MMX4Context") -> int:
        try:
            self.current_energy_pool = int(ctx.stored_data.get(self._energy_key(ctx), 0) or 0)
        except (TypeError, ValueError, AttributeError):
            self.current_energy_pool = 0
        return self.current_energy_pool

    def _is_hp_value_in_level(self, current_hp: int, max_health_value: int) -> bool:
        """
        MMX4's active HP address is only safe while gameplay is active.
        This guard is used for HP-based systems like EnergyLink healing and
        DamageLink. DeathLink no longer uses HP at all; it is life-counter based.
        """
        if time.time() < self.stage_clear_cooldown_until and current_hp <= 0:
            return False
        if 0 < current_hp <= max_health_value:
            return True
        if current_hp == 0 and self.was_in_level and self.last_hp is not None and self.last_hp > 0:
            return True
        return False

    def _mark_stage_clear_safe_window(self) -> None:
        self.stage_clear_cooldown_until = time.time() + 30.0
        self.stage_clear_suppress_until_positive_hp = True
        self.was_in_level = False
        self.last_hp = None
        self.ignore_next_damage = False
        self.ignore_next_death = False
        logger.info("MMX4 stage clear/loading window detected; pausing DamageLink and EnergyLink transition effects.")

    async def _add_energy_to_pool(self, ctx: "MMX4Context", amount: int) -> None:
        if amount <= 0 or not self._slot_option_enabled("energy_link"):
            return

        await ctx.send_msgs([{
            "cmd": "Set",
            "key": self._energy_key(ctx),
            "default": 0,
            "want_reply": True,
            "operations": [{"operation": "add", "value": int(amount) * ENERGY_LINK_EXCHANGE_RATE}]
        }])
        logger.info(f"Deposited {amount} HP of energy into EnergyLink.")
        self._update_inventory_tab_safe(ctx)

    async def _spend_energy(self, ctx: "MMX4Context", hp: int) -> None:
        await ctx.send_msgs([{
            "cmd": "Set",
            "key": self._energy_key(ctx),
            "default": 0,
            "want_reply": True,
            "operations": [
                {"operation": "add", "value": -hp * ENERGY_LINK_EXCHANGE_RATE},
                {"operation": "max", "value": 0},
            ]
        }])

    async def _process_energy_pickups(self, ctx: "MMX4Context") -> None:
        if not self._slot_option_enabled("energy_link"):
            return

        # The number of items already paid into the pool is kept in server data
        # storage, so restarting or reconnecting the client never pays twice.
        key = f"MMX4EnergyPaid_{ctx.team}_{ctx.slot}"
        ctx.set_notify(key)
        if key not in ctx.stored_data:
            return  # wait for the server to answer

        items = ctx.items_received
        paid = max(self.processed_energy_item_count, ctx.stored_data[key] or 0)
        if len(items) <= paid:
            return

        amount = sum(ENERGY_LINK_PICKUP_VALUES.get(item.item, 0) for item in items[paid:])
        self.processed_energy_item_count = len(items)
        await ctx.send_msgs([{
            "cmd": "Set", "key": key, "default": 0, "want_reply": True,
            "operations": [{"operation": "max", "value": len(items)}]
        }])
        await self._add_energy_to_pool(ctx, amount)

    async def _process_pickup_energy(self, ctx: "MMX4Context", offset: int, item_data_location: int, loc_id: int) -> None:
        if not self._slot_option_enabled("energy_link"):
            return

        # The pickup log keeps appending entries. A repeated 1-up/life/weapon
        # pickup at a new offset should pay again, but re-reading the same log
        # entry should not.
        log_key = (offset, item_data_location)
        if log_key in self.processed_pickup_log_entries:
            return
        self.processed_pickup_log_entries.add(log_key)

        if loc_id in ONCE_PICKUP_ENERGY_VALUES:
            if loc_id in self.energy_once_locations_paid:
                return
            self.energy_once_locations_paid.add(loc_id)
            await self._add_energy_to_pool(ctx, ONCE_PICKUP_ENERGY_VALUES[loc_id])
            return

        amount = REPEATABLE_PICKUP_ENERGY_VALUES.get(loc_id, 0)
        if amount:
            await self._add_energy_to_pool(ctx, amount)

    def _received_item_counts(self, ctx: "MMX4Context") -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in getattr(ctx, "items_received", []) or []:
            name = ITEM_ID_TO_NAME.get(item.item, f"Unknown {item.item}")
            counts[name] = counts.get(name, 0) + 1
        return counts

    def _inventory_lines(self, ctx: "MMX4Context") -> list[str]:
        player_name = ctx.player_names.get(ctx.slot, "Player") if getattr(ctx, "player_names", None) and ctx.slot else "Player"
        hp = "?" if self.current_hp is None else str(self.current_hp)
        lives = "?" if self.current_lives is None else str(self.current_lives)
        max_hp = "?" if self.current_max_hp is None else str(self.current_max_hp)
        lines = [
            f"Mega Man X4 - {player_name}",
            f"HP: {hp}/{max_hp}",
            f"DeathLink Amnesty: {self._deathlink_amnesty_value()} | Lives: {lives}",
            f"EnergyLink Pool: {self.current_energy_pool // ENERGY_LINK_EXCHANGE_RATE} HP",
            f"DeathLink: {'On' if self._slot_option_enabled('death_link') else 'Off'}",
            f"DamageLink: {'On' if self._slot_option_enabled('damage_link') else 'Off'}",
            f"Auto Heal: {'On' if self._slot_option_enabled('energy_link_auto_heal') else 'Off'}",
            f"Infinite Nova: {'On' if self._slot_option_enabled('infinite_nova_strike') else 'Off'}",
            "",
            "Received Items:",
        ]

        counts = self._received_item_counts(ctx)
        if not counts:
            lines.append("  None yet")
            return lines

        # Keep the overlay readable. Important/progression items are displayed first,
        # and repeated filler shows as Name xN instead of taking many rows.
        preferred_order = [
            "Lightning Web", "Aiming Laser", "Double Cyclone", "Rising Fire", "Ground Hunter", "Soul Body",
            "Twin Slasher", "Frost Tower", "Helmet Upgrade", "Body Upgrade", "Plasma Shot Upgrade",
            "Stock Charge Upgrade", "Legs Upgrade", "Heart Tank", "Sub Tank", "Weapon Energy Tank",
            "Extra Lives Tank", "Web Spider Stage Access", "Cyber Peacock Stage Access", "Storm Owl Stage Access",
            "Magma Dragoon Stage Access", "Jet Stingray Stage Access", "Split Mushroom Stage Access",
            "Slash Beast Stage Access", "Frost Walrus Stage Access", "Small Energy", "Large Energy",
            "Small Weapon Energy", "Large Weapon Energy", "Extra Life", "Victory",
        ]
        ordered_names = [name for name in preferred_order if name in counts]
        ordered_names.extend(sorted(name for name in counts if name not in preferred_order))

        for name in ordered_names[:16]:
            count = counts[name]
            lines.append(f"  {name}" if count == 1 else f"  {name} x{count}")
        if len(ordered_names) > 16:
            lines.append(f"  ...and {len(ordered_names) - 16} more")
        return lines

    def _update_inventory_tab_safe(self, ctx: "MMX4Context") -> None:
        label = getattr(self, "inventory_tab", None)
        if label is not None:
            label.text = "\n".join(self._inventory_lines(ctx))

    def attach_gui_tab(self, ctx: "MMX4Context") -> None:
        """Attach a compact inventory overlay to the Kivy Window.

        This uses a small collapsible overlay. It
        starts lower than the connection/server controls and can be collapsed by
        clicking the header so it does not sit over the main client UI.
        """
        if self.inventory_tab is not None:
            return

        from kivy.clock import Clock

        def build_overlay(_dt):
            if self.inventory_tab is not None:
                return

            from kivy.core.window import Window
            from kivy.uix.boxlayout import BoxLayout
            from kivy.uix.button import Button
            from kivy.uix.label import Label
            from kivy.uix.scrollview import ScrollView

            width = 360
            expanded_height = 330
            collapsed_height = 34
            box = BoxLayout(
                orientation="vertical",
                size_hint=(None, None),
                size=(width, expanded_height),
                x=max(0, Window.width - width - 12),
                y=max(80, Window.height - expanded_height - 90),
                padding=(6, 6),
                spacing=3,
            )
            from kivy.graphics import Color, Rectangle
            with box.canvas.before:
                Color(0.03, 0.04, 0.06, 1)
                bg_rect = Rectangle(pos=box.pos, size=box.size)
            box.bind(pos=lambda instance, value: setattr(bg_rect, "pos", value))
            box.bind(size=lambda instance, value: setattr(bg_rect, "size", value))

            def keep_inside(*_args):
                target_height = expanded_height if self.inventory_expanded else collapsed_height
                box.size = (width, target_height)
                box.x = max(0, Window.width - width - 12)
                box.y = max(80, Window.height - target_height - 90)

            header = Button(
                text="MMX4 Inventory (click to hide)",
                size_hint=(1, None),
                height=28,
            )

            scroll = ScrollView(size_hint=(1, 1), do_scroll_x=False, do_scroll_y=True)
            label = Label(
                text="\n".join(self._inventory_lines(ctx)),
                halign="left",
                valign="top",
                size_hint=(1, None),
                markup=False,
            )
            label.bind(
                width=lambda instance, value: setattr(instance, "text_size", (value, None)),
                texture_size=lambda instance, value: setattr(instance, "height", value[1]),
            )
            scroll.add_widget(label)

            def toggle_visible(_instance):
                self.inventory_expanded = not self.inventory_expanded
                scroll.opacity = 1 if self.inventory_expanded else 0
                scroll.disabled = not self.inventory_expanded
                header.text = "MMX4 Inventory (click to hide)" if self.inventory_expanded else "MMX4 Inventory (click to show)"
                keep_inside()

            header.bind(on_release=toggle_visible)
            Window.bind(size=keep_inside)
            box.add_widget(header)
            box.add_widget(scroll)
            Window.add_widget(box)
            self.inventory_box = box
            self.inventory_tab = label
            keep_inside()
            logger.info("Added MMX4 Inventory overlay to client UI.")

        Clock.schedule_once(build_overlay, 0)

    async def _show_energy_link_ui(self, ctx: "MMX4Context", current_hp: int, max_health_value: int, force: bool = False) -> None:
        if not self._slot_option_enabled("energy_link"):
            return

        pool = self._get_energy_pool(ctx)
        self.current_hp = current_hp
        self.current_max_hp = max_health_value
        self._update_inventory_tab_safe(ctx)
        now = time.time()
        message = f"EnergyLink: {pool // ENERGY_LINK_EXCHANGE_RATE} HP | HP: {current_hp}/{max_health_value}"

        # Only print/display when the visible status actually changes.
        # This prevents the client log from being spammed every watcher tick.
        if not force and message == self.last_energy_status_text:
            return

        self.last_energy_status_text = message
        self.last_energy_pool = pool
        self.last_energy_ui_time = now
        logger.info(message)


    async def command_heal(self, ctx: "MMX4Context", raw_amount: str = "999") -> None:
        """Spend EnergyLink to heal current HP when auto-heal is disabled."""
        if not self._slot_option_enabled("energy_link"):
            logger.info("Cannot heal: EnergyLink is disabled for this slot.")
            return

        try:
            amount = int(str(raw_amount).strip())
        except (TypeError, ValueError):
            amount = 999
        amount = max(1, amount)

        try:
            current_hp = await self._read_current_hp(ctx)
        except emu.RequestFailedError:
            logger.info("Cannot heal: DuckStation is not connected or HP could not be read.")
            return

        max_hp = 32
        for item in getattr(ctx, "items_received", []) or []:
            if getattr(item, "item", None) == 14575113:
                max_hp += 2

        if not self._is_hp_value_in_level(current_hp, max_hp):
            logger.info("Cannot heal: current HP does not look like active level gameplay.")
            return

        pool = self._get_energy_pool(ctx)
        missing_hp = max(0, max_hp - current_hp)
        max_affordable = pool // ENERGY_LINK_EXCHANGE_RATE
        heal_amount = min(amount, missing_hp, max_affordable)

        if heal_amount <= 0:
            logger.info(f"Cannot heal: HP {current_hp}/{max_hp}, EnergyLink pool {pool // ENERGY_LINK_EXCHANGE_RATE} HP.")
            return

        await self._spend_energy(ctx, heal_amount)

        await self._write_current_hp(ctx, current_hp + heal_amount)
        self.current_hp = current_hp + heal_amount
        self.current_max_hp = max_hp
        self._update_inventory_tab_safe(ctx)
        logger.info(f"Healed {heal_amount} HP from EnergyLink. HP is now {current_hp + heal_amount}/{max_hp}.")

    async def _handle_link_features(self, ctx: "MMX4Context", max_health_value: int) -> None:
        current_hp = self.read_results[4][0]
        current_lives = self.read_results[5][0]
        self.current_hp = current_hp
        self.current_lives = current_lives
        self.current_max_hp = max_health_value
        self._get_energy_pool(ctx)

        # Stage-clear / loading precautions only pause DamageLink and EnergyLink.
        in_stage_transition = False
        if self.stage_clear_suppress_until_positive_hp:
            if 0 < current_hp <= max_health_value:
                self.stage_clear_suppress_until_positive_hp = False
                self.stage_clear_cooldown_until = 0.0
            else:
                in_stage_transition = True

        if time.time() < self.stage_clear_cooldown_until and current_hp <= 0:
            in_stage_transition = True

        action_state = self.read_results[6][0]
        alive = 0 < current_hp <= max_health_value and action_state != ACTION_STATE_DEAD
        # A death is the first tick in the dead state after live gameplay, so
        # menus and the title screen can never count as one.
        died = self.was_alive and action_state == ACTION_STATE_DEAD
        if alive:
            self.was_alive = True
        elif died:
            self.was_alive = False

        # First level load, and the first load after a game over: set the life
        # counter to the configured DeathLink amnesty.
        if alive and (
            not self.initial_tutorial_amnesty_applied
            or (self.restore_lives_pending and self._slot_option_enabled("death_link"))
        ):
            amnesty_lives = self._deathlink_amnesty_value()
            await self._write_life_count_delayed(amnesty_lives)
            current_lives = amnesty_lives
            self.current_lives = current_lives
            self.initial_tutorial_amnesty_applied = True
            self.restore_lives_pending = False
            logger.info(f"Set MMX4 lives to DeathLink amnesty value: {amnesty_lives}.")

        await self._show_energy_link_ui(ctx, current_hp, max_health_value)

        if self.force_death_pending:
            self.force_death_pending = False
            amnesty_lives = self._deathlink_amnesty_value()
            self.pending_life_reset_value = amnesty_lives
            self.pending_life_reset_until = time.time() + 8.0
            self.deathlink_suppress_outgoing_until = time.time() + 8.0

            # Fill lives before forcing the death, then keep reapplying below for a
            # few seconds because MMX4 may decrement the counter during the death flow.
            await self._write_life_count_delayed(amnesty_lives)
            await self._force_player_death(ctx)
            current_lives = amnesty_lives
            self.current_lives = current_lives
            self.last_life_count = current_lives
            self.was_alive = False  # this death must not be sent back out
            self.last_hp = None
            logger.info(f"Received DeathLink; forced MMX4 death and reset lives to amnesty value: {amnesty_lives}.")
            self._update_inventory_tab_safe(ctx)
            return

        # Keep the amnesty reset alive through the death/respawn transition.
        if self.pending_life_reset_until and time.time() < self.pending_life_reset_until:
            reset_value = max(1, int(self.pending_life_reset_value or self._deathlink_amnesty_value()))
            if current_lives < reset_value:
                await self._write_life_count_delayed(reset_value)
                current_lives = reset_value
                self.current_lives = current_lives
        elif self.pending_life_reset_until:
            self.pending_life_reset_until = 0.0
            self.pending_life_reset_value = 0

        # DeathLink is sent on a game over: dying with no spare lives left.
        # last_life_count is the value from before this death.
        if died and self.last_life_count == 0:
            self.restore_lives_pending = True
            if self._slot_option_enabled("death_link") and not ctx.finished_game:
                await ctx.send_msgs([{
                    "cmd": "Bounce",
                    "tags": ["DeathLink"],
                    "data": {
                        "time": time.time(),
                        "uuid": self.damage_link_uuid,
                        "source": ctx.player_names[ctx.slot],
                        "cause": f"{ctx.player_names[ctx.slot]} got a game over in Mega Man X4"
                    }
                }])
                logger.info("Sent DeathLink for a Mega Man X4 game over.")

        # DamageLink outgoing. Runs before auto-heal so healing cannot hide a hit.
        if (
            self._slot_option_enabled("damage_link")
            and not in_stage_transition
            and self.last_hp is not None
            and current_hp < self.last_hp
            # A forced DeathLink death empties HP; do not share that as damage.
            and not (current_hp == 0 and time.time() < self.deathlink_suppress_outgoing_until)
        ):
            damage_points = (self.last_hp - current_hp) * DAMAGE_LINK_POINTS_PER_HP
            if current_hp > 0:
                damage_points = min(damage_points, DAMAGE_LINK_NORMAL_CAP_POINTS)
            await ctx.send_msgs([{
                "cmd": "Bounce",
                "tags": ["SharedDamage"],
                "data": {
                    "time": time.time(),
                    "uuid": self.damage_link_uuid,
                    "source": ctx.player_names[ctx.slot],
                    "damage_points": damage_points,
                    "cause": f"{ctx.player_names[ctx.slot]} took damage in Mega Man X4"
                }
            }])

        # DamageLink incoming. Only applied during live gameplay; dropped otherwise.
        if self.pending_damage > 0:
            if alive and not in_stage_transition:
                damage_points = self.pending_damage + self.pending_damage_point_remainder
                hp_damage, self.pending_damage_point_remainder = divmod(damage_points, DAMAGE_LINK_POINTS_PER_HP)
                if hp_damage > 0:
                    current_hp = max(0, current_hp - hp_damage)
                    await self._write_current_hp_delayed(current_hp)
                    self.current_hp = current_hp
                    if current_hp == 0:
                        # Writing 0 HP alone does not start the death sequence.
                        await self._force_player_death(ctx)
            else:
                self.pending_damage_point_remainder = 0
            self.pending_damage = 0

        # EnergyLink auto-heal only runs while alive and outside loading/stage-clear transitions.
        if (
            self._slot_option_enabled("energy_link")
            and self._slot_option_enabled("energy_link_auto_heal")
            and not in_stage_transition
            and alive
            and current_hp > 0
        ):
            pool = self._get_energy_pool(ctx)
            heal_amount = min(max_health_value - current_hp, pool // ENERGY_LINK_EXCHANGE_RATE)
            if heal_amount > 0:
                await self._spend_energy(ctx, heal_amount)
                current_hp += heal_amount
                self.current_hp = current_hp
                await self._write_current_hp_delayed(current_hp)

        self.last_hp = None if in_stage_transition else current_hp
        # Only remember the life counter while alive, so a decrement during the
        # death animation cannot turn an ordinary death into a game over.
        if alive:
            self.last_life_count = current_lives
        self._update_inventory_tab_safe(ctx)

    async def game_watcher(self, ctx: "MMX4Context") -> None:
        if ctx.server is None:
            return

        if ctx.slot is None:
            return

        if not self.gui_tab_attach_tried:
            self.gui_tab_attach_tried = True
            self.attach_gui_tab(ctx)

        if self.needs_tag_update:
            self.needs_tag_update = False
            await ctx.send_msgs([{
                "cmd": "ConnectUpdate",
                "tags": list(ctx.tags)
            }])

        if self.needs_energy_setup:
            self.needs_energy_setup = False
            energy_key = self._energy_key(ctx)
            ctx.set_notify(energy_key)
            await ctx.send_msgs([{
                "cmd": "Set",
                "key": energy_key,
                "default": 0,
                "want_reply": True,
                "operations": []
            }])
        try:
            # Read Values
            self.read_results = await emu.read(ctx.emu, [
                (ADDRESS_ARMOR_PICKED_UP, 5, self.ram), # 0 = armor picked up
                (ADDRESS_BOSSES_DEFEATED, 22, self.ram), # 1 = bosses defeated
                (ADDRESS_WEAPON_SELECTED, 1, self.ram), # 2 = selected weapon
                (ADDRESS_SELECT_PRESSED, 1, self.ram), # 3 = select pressed
                (ADDRESS_CURRENT_HEALTH, 1, self.ram), # 4 = current health
                (ADDRESS_LIFE_COUNT, 1, self.ram), # 5 = life count
                (ADDRESS_ACTION_STATE, 1, self.ram) # 6 = action state
                ]);
            await self.location_check(ctx)
            await self._process_energy_pickups(ctx)
            #await self.received_items_check(ctx)
            # Calculate our unlocked items
            unlocked_weapons_value = 0
            unlocked_armor_value = 0
            unlocked_buster_value = 0
            # 0x20 base
            max_health_value = 32
            unlocked_tanks_value = 0
            stage_access_writes = [0, 0, 0, 0, 0, 0, 0, 0, 1]
            extra_lives_tank_count = 0
            for item in ctx.items_received:
                item_id = item.item
                # Weapons
                if item_id == 14575100:
                    unlocked_weapons_value |= 0b00000001
                if item_id == 14575101:
                    unlocked_weapons_value |= 0b00100000
                if item_id == 14575102:
                    unlocked_weapons_value |= 0b01000000
                if item_id == 14575103:
                    unlocked_weapons_value |= 0b00001000
                if item_id == 14575104:
                    unlocked_weapons_value |= 0b00010000
                if item_id == 14575105:
                    unlocked_weapons_value |= 0b00000100
                if item_id == 14575106:
                    unlocked_weapons_value |= 0b10000000
                if item_id == 14575107:
                    unlocked_weapons_value |= 0b00000010
                # Helmet
                if item_id == 14575108:
                    unlocked_armor_value |= 0b1
                # Body
                if item_id == 14575109:
                    unlocked_armor_value |= 0b10
                # Arms
                if item_id == 14575110:
                    unlocked_buster_value |= 0b10
                if item_id == 14575111:
                    unlocked_buster_value |= 0b01
                # Legs
                if item_id == 14575112:
                    unlocked_armor_value |= 0b1000
                # Heart Tanks
                if item_id == 14575113:
                    max_health_value += 2
                # Sub Tanks
                if item_id == 14575114:
                    if unlocked_tanks_value & 0b00010000 > 0:
                        unlocked_tanks_value |= 0b00100000
                    else:
                        unlocked_tanks_value |= 0b00010000
                # Weapon Energy Tank
                if item_id == 14575115:
                    unlocked_tanks_value |= 0b01000000
                # Extra Lives Tank
                if item_id == 14575116:
                    unlocked_tanks_value |= 0b10000000
                    extra_lives_tank_count += 1
                # Stage Access
                if item_id >= 14575200 and item_id <= 14575207:
                    index = item_id - 14575200
                    stage_access_writes[index] = 1
                # Victory / boss item
                # Once this has been received, stop sending outgoing DeathLinks.
                # Incoming DeathLinks are still accepted if DeathLink is enabled.
                if not ctx.finished_game and item_id == 14575400:
                    ctx.finished_game = True
                    await ctx.send_msgs([{
                        "cmd": "StatusUpdate",
                        "status": ClientStatus.CLIENT_GOAL
                    }])

            self.extra_lives_tank_count = extra_lives_tank_count

            override_weapon = False
            # Detect selected weapon to allow charging any weapon as long as you have either plasma shot or stock charge
            if self.read_results[2][0] > 0 and unlocked_buster_value & 0b11 > 0:
                override_weapon = True

            # Detect select press to switch between buster types
            if self.read_results[3][0] & 1 == 1:
                self.weapon += 1
                if self.weapon == 1 and unlocked_buster_value & 0b01 == 0:
                    self.weapon += 1
                if self.weapon == 2 and unlocked_buster_value & 0b10 == 0:
                    self.weapon = 0
                if self.weapon >= 3:
                    self.weapon = 0

            if self.weapon > 0 or override_weapon:
                unlocked_armor_value |= 0b100

# Collect our edits
            addresses_to_write = [
                (ADDRESS_WEAPONS_FLAGS, [unlocked_weapons_value], self.ram), # Weapons
                (ADDRESS_ARMOR_FLAGS, [unlocked_armor_value], self.ram), # Armor
                (ADDRESS_ARMS_FLAGS, [self.weapon], self.ram), # Buster Type
                (ADDRESS_MAX_HEALTH, [max_health_value], self.ram), # Max Health
                (ADDRESS_TANK_FLAGS, [unlocked_tanks_value], self.ram), # Tanks
                (ADDRESS_STAGE_ACCESS, stage_access_writes, self.ram) # Stage Access
                ]

            # Optional YAML setting: keep Nova Strike / Giga Attack energy full.
            if self._slot_option_enabled("infinite_nova_strike"):
                addresses_to_write.append((ADDRESS_NOVA_STRIKE_ENERGY, [0x30], self.ram)) # Infinite Nova Strike

            # Energylink, Deathlink & Damagelink
            await self._handle_link_features(ctx, max_health_value)
            if self.hp_changed:
                self.hp_changed = False
                addresses_to_write.append((ADDRESS_CURRENT_HEALTH, self.hp_to_write, self.ram))

            if self.lives_changed:
                self.lives_changed = False
                addresses_to_write.append((ADDRESS_LIFE_COUNT, self.lives_to_write, self.ram))

            # Write Values
            await emu.write(ctx.emu, addresses_to_write)
            return


        except emu.RequestFailedError:
            # DuckStation went away. The watcher loop will look for it again.
            pass

    async def location_check(self, ctx: "MMX4Context"):
        locs_to_send = set()
        # Read Armor Picked Up
        unlocked_armor = self.read_results[0]
        for i in range(0, 5):
            if unlocked_armor[i] > 0:
                # Head
                if i == 0:
                    locs_to_send.add(14574108)
                # Body
                elif i == 1:
                    locs_to_send.add(14574117)
                # Arms 1
                elif i == 2:
                    locs_to_send.add(14574112)
                # Arms 2
                elif i == 3:
                    locs_to_send.add(14574113)
                # Legs
                elif i == 4:
                    locs_to_send.add(14574102)

        # Read Bosses Defeated
        defeated_bosses = self.read_results[1]
        if len(defeated_bosses) == 22:
            defeated_bosses_bytes = bytes(defeated_bosses)
            if self.last_bosses_defeated_bytes is not None:
                if any(defeated_bosses_bytes[i] > self.last_bosses_defeated_bytes[i] for i in range(22)):
                    self._mark_stage_clear_safe_window()
            self.last_bosses_defeated_bytes = defeated_bosses_bytes

            for i in range(0, 22):
                if defeated_bosses[i] > 0:
                    # Intro Boss
                    if i == 0:
                        locs_to_send.add(14574100)
                        locs_to_send.add(14574101)
                    # Web Spider
                    elif i == 1:
                        locs_to_send.add(14574104)
                        locs_to_send.add(14574105)
                    # Cyber Peacock
                    elif i == 2:
                        locs_to_send.add(14574109)
                        locs_to_send.add(14574110)
                    # Storm Owl
                    elif i == 3:
                        locs_to_send.add(14574114)
                        locs_to_send.add(14574115)
                    # Magma Dragoon
                    elif i == 4:
                        locs_to_send.add(14574118)
                        locs_to_send.add(14574119)
                    # Jet Stingray
                    elif i == 5:
                        locs_to_send.add(14574122)
                        locs_to_send.add(14574123)
                    # Split Mushroom
                    elif i == 6:
                        locs_to_send.add(14574125)
                        locs_to_send.add(14574126)
                    # Slash Beast
                    elif i == 7:
                        locs_to_send.add(14574128)
                        locs_to_send.add(14574129)
                    # Frost Walrus
                    elif i == 8:
                        locs_to_send.add(14574133)
                        locs_to_send.add(14574134)
                    # Memorial Hall Colonel
                    elif i == 9:
                        locs_to_send.add(14574135)
                    # Space Port Colonel
                    elif i == 10:
                        locs_to_send.add(14574136)
                    # Double / Iris
                    elif i == 11:
                        locs_to_send.add(14574137)
                    # General
                    elif i == 12:
                        locs_to_send.add(14574138)
                    # Web Spider Rematch
                    elif i == 13:
                        locs_to_send.add(14574139)
                    # Cyber Peacock Rematch
                    elif i == 14:
                        locs_to_send.add(14574140)
                    # Storm Owl Rematch
                    elif i == 15:
                        locs_to_send.add(14574141)
                    # Magma Dragoon Rematch
                    elif i == 16:
                        locs_to_send.add(14574142)
                    # Jet Stingray Rematch
                    elif i == 17:
                        locs_to_send.add(14574143)
                    # Split Mushroom Rematch
                    elif i == 18:
                        locs_to_send.add(14574144)
                    # Slash Beast Rematch
                    elif i == 19:
                        locs_to_send.add(14574145)
                    # Frost Walrus Rematch
                    elif i == 20:
                        locs_to_send.add(14574146)
                    # Sigma
                    elif i == 21:
                        locs_to_send.add(14574300)

        # Read Items Picked Up
        offset = 0
        while offset < 0x1000:  # the log is short; never run away on garbage memory
            items_picked_up = (await emu.read(ctx.emu, [(ADDRESS_ITEMS_PICKED_UP + offset, 4, self.ram)]))[0]
            item_data_location = int.from_bytes(items_picked_up, "little")
            if item_data_location == 0:
                break

            loc_id_for_energy = PICKUP_POINTER_TO_LOCATION_ID.get(item_data_location)
            if not self.pickup_log_baselined:
                # Entries already there when the client started were paid before.
                self.processed_pickup_log_entries.add((offset, item_data_location))
            elif loc_id_for_energy is not None:
                await self._process_pickup_energy(ctx, offset, item_data_location, loc_id_for_energy)

            # Intro Stage
            if item_data_location == 0x800F4D30:
                locs_to_send.add(14574200)
            elif item_data_location == 0x800F4D40:
                locs_to_send.add(14574201)
            elif item_data_location == 0x800F4D38:
                locs_to_send.add(14574202)
            # Web Spider
            elif item_data_location == 0x800F52B0:
                locs_to_send.add(14574203)
            elif item_data_location == 0x800F52C0:
                locs_to_send.add(14574204)
            elif item_data_location == 0x800F52B8:
                locs_to_send.add(14574103)
            # Cyber Peacock
            elif item_data_location == 0x800F7438:
                locs_to_send.add(14574106)
            elif item_data_location == 0x800F7440:
                locs_to_send.add(14574107)
            # Storm Owl
            elif item_data_location == 0x800F7700:
                locs_to_send.add(14574205)
            elif item_data_location == 0x800F7978:
                locs_to_send.add(14574206)
            elif item_data_location == 0x800F76F8:
                locs_to_send.add(14574111)
            # Magma Dragoon
            elif item_data_location == 0x800F6854:
                locs_to_send.add(14574116)
            elif item_data_location == 0x800F66B4:
                locs_to_send.add(14574207)
            elif item_data_location == 0x800F66BC:
                locs_to_send.add(14574208)
            elif item_data_location == 0x800F685C:
                locs_to_send.add(14574209)
            # Jet Stingray
            elif item_data_location == 0x800F6C40:
                locs_to_send.add(14574120)
            elif item_data_location == 0x800F6E98:
                locs_to_send.add(14574121)
            elif item_data_location == 0x800F6EA0:
                locs_to_send.add(14574210)
            # Split Mushroom
            elif item_data_location == 0x800F6320:
                locs_to_send.add(14574124)
            elif item_data_location == 0x800F6328:
                locs_to_send.add(14574211)
            elif item_data_location == 0x800F6330:
                locs_to_send.add(14574212)
            # Slash Beast
            elif item_data_location == 0x800F7D3C:
                locs_to_send.add(14574127)
            elif item_data_location == 0x800F7D44:
                locs_to_send.add(14574213)
            # Frost Walrus
            elif item_data_location == 0x800F56C0:
                locs_to_send.add(14574214)
            elif item_data_location == 0x800F56C8:
                locs_to_send.add(14574215)
            elif item_data_location == 0x800F56B8:
                locs_to_send.add(14574216)
            elif item_data_location == 0x800F56B0:
                locs_to_send.add(14574217)
            elif item_data_location == 0x800F5660:
                locs_to_send.add(14574218)
            elif item_data_location == 0x800F5680:
                locs_to_send.add(14574219)
            elif item_data_location == 0x800F5688:
                locs_to_send.add(14574220)
            elif item_data_location == 0x800F5690:
                locs_to_send.add(14574221)
            elif item_data_location == 0x800F5698:
                locs_to_send.add(14574222)
            elif item_data_location == 0x800F56A0:
                locs_to_send.add(14574223)
            elif item_data_location == 0x800F56A8:
                locs_to_send.add(14574224)
            elif item_data_location == 0x800F5668:
                locs_to_send.add(14574225)
            elif item_data_location == 0x800F5678:
                locs_to_send.add(14574226)
            elif item_data_location == 0x800F5868:
                locs_to_send.add(14574227)
            elif item_data_location == 0x800F5658:
                locs_to_send.add(14574130)
            elif item_data_location == 0x800F5670:
                locs_to_send.add(14574131)
            elif item_data_location == 0x800F5860:
                locs_to_send.add(14574132)
            # Final Weapon 1
            elif item_data_location == 0x800F86CC:
                locs_to_send.add(14574228)
            elif item_data_location == 0x800F8564:
                locs_to_send.add(14574229)
            elif item_data_location == 0x800F855C:
                locs_to_send.add(14574230)
            # Final Weapon 2
            elif item_data_location == 0x800F87E0:
                locs_to_send.add(14574231)
            elif item_data_location == 0x800F87E8:
                locs_to_send.add(14574232)
            elif item_data_location == 0x800F87F0:
                locs_to_send.add(14574233)
            elif item_data_location == 0x800F87F8:
                locs_to_send.add(14574234)
            elif item_data_location == 0x800F8910:
                locs_to_send.add(14574235)
            elif item_data_location == 0x800F8918:
                locs_to_send.add(14574236)
            elif item_data_location == 0x800F8920:
                locs_to_send.add(14574237)
            offset += 4

        self.pickup_log_baselined = True
        # Forget entries past the end so a cleared and refilled log pays again.
        self.processed_pickup_log_entries = {e for e in self.processed_pickup_log_entries if e[0] < offset}

        defeated_locs_seen = locs_to_send.intersection(DEFEATED_LOCATION_IDS)
        if defeated_locs_seen:
            checked_locations = set(getattr(ctx, "checked_locations", set()) or set())
            newly_seen_defeated_locs = defeated_locs_seen - self.previous_defeated_locations_seen

            # The boss flag can already be set by the time the client polls.
            # Protect EnergyLink/DamageLink during weapon-get and stage-clear transitions.
            if newly_seen_defeated_locs and not newly_seen_defeated_locs.issubset(checked_locations):
                self._mark_stage_clear_safe_window()

            self.previous_defeated_locations_seen.update(defeated_locs_seen)

        if locs_to_send is not None:
            await ctx.send_msgs([{"cmd": "LocationChecks", "locations": list(locs_to_send)}])
        return

    async def received_items_check(self, ctx: "MMX4Context") -> None:
        return



class MMX4CommandProcessor(ClientCommandProcessor):
    def _cmd_heal(self, amount: str = "999") -> None:
        """Spend EnergyLink to heal: /heal or /heal <amount>"""
        Utils.async_start(self.ctx.client.command_heal(self.ctx, amount))


class MMX4Context(CommonContext):
    game = "Mega Man X4"
    items_handling = 0b111
    want_slot_data = True
    command_processor = MMX4CommandProcessor

    def __init__(self, server_address, password):
        super().__init__(server_address, password)
        self.client = MMX4Client()
        self.emu = None  # DuckStation memory, once the patched game is found

    async def server_auth(self, password_requested: bool = False):
        if password_requested and not self.password:
            await super().server_auth(password_requested)
        await self.get_username()
        await self.send_connect()

    def on_package(self, cmd: str, args: dict) -> None:
        self.client.on_package(self, cmd, args)

    def make_gui(self):
        ui = super().make_gui()
        ui.base_title = "Archipelago Mega Man X4 Client (DuckStation)"
        return ui


async def find_game(ctx: MMX4Context) -> str:
    """Attaches ctx.emu to a DuckStation running the game. Returns a status message."""
    status = "Waiting for DuckStation (with ExportSharedMemory turned on)..."
    for memory in emu.open_instances():
        if await ctx.client.validate_rom(memory):
            ctx.emu = memory
            ctx.client.reset_game_state()
            return "Connected to Mega Man X4 in DuckStation."
        memory.close()
        status = "Found DuckStation. Waiting for the patched Mega Man X4 to load..."
    return status


async def game_loop(ctx: MMX4Context) -> None:
    last_status = ""
    while not ctx.exit_event.is_set():
        try:
            if ctx.emu is not None and not await ctx.client.validate_rom(ctx.emu):
                ctx.emu.close()
                ctx.emu = None
            status = await find_game(ctx) if ctx.emu is None else last_status
            if status != last_status:
                logger.info(status)
                last_status = status
            if ctx.emu is not None and ctx.server is not None and ctx.slot is not None:
                await ctx.client.game_watcher(ctx)
        except Exception:
            logger.exception("Error while watching the game")

        try:
            await asyncio.wait_for(ctx.exit_event.wait(), 0.25 if ctx.emu is not None else 2.0)
        except asyncio.TimeoutError:
            pass


def start_game(patch_file: str) -> dict:
    """Patches the ROM and opens it in DuckStation. Returns the patch's metadata."""
    import Patch
    import settings
    try:
        metadata, cue_file = Patch.create_rom_file(patch_file)
    except Exception as error:
        logger.exception(error)
        Utils.messagebox("Error Patching Game", str(error), True)
        return {}
    try:
        emu.launch(str(settings.get_settings().mmx4_options.duckstation_path), cue_file)
    except Exception as error:
        logger.exception(error)
        logger.info(f"Could not start DuckStation. Open this file in it yourself: {cue_file}")
    return metadata


def launch_client(*args: str) -> None:
    async def main():
        parser = get_base_parser()
        parser.add_argument("patch_file", default="", type=str, nargs="?", help="Path to an .apmmx4 file")
        options = parser.parse_args(args)

        if options.patch_file:
            server = start_game(options.patch_file).get("server")
            if server:
                options.connect = server

        ctx = MMX4Context(options.connect, options.password)
        ctx.server_task = asyncio.create_task(server_loop(ctx), name="ServerLoop")
        if gui_enabled:
            ctx.run_gui()
        ctx.run_cli()
        watcher = asyncio.create_task(game_loop(ctx), name="GameLoop")

        await ctx.exit_event.wait()
        await watcher
        await ctx.shutdown()

    Utils.init_logging("MMX4Client", exception_logger="Client")
    import colorama
    colorama.just_fix_windows_console()
    asyncio.run(main())
    colorama.deinit()
