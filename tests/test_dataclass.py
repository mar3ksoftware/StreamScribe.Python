"""Tests for the @scribe_model dataclass adapter (the [ScribeSerializable] analogue)."""

import sys
import unittest
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from enum import IntEnum

from streamscribe import (
    deserialize,
    deserialize_dataclass,
    scribe_field,
    scribe_model,
    serialize,
    serialize_dataclass,
)


@dataclass
@scribe_model
class Vec:
    x: int = scribe_field(order=0, type="int32")
    y: int = scribe_field(order=1, type="int32")


@dataclass
@scribe_model(name="MyApp.Messages.Player")
class Player:
    health: int = scribe_field(order=1, type="int16", endian="big")
    name: str = scribe_field(order=0)
    pos: Vec = scribe_field(order=2)
    scores: list = scribe_field(order=3, type="array", element={"type": "uint32"})
    active: bool = scribe_field(order=4, type="bool", default=True)


class Mode(IntEnum):
    Off = 0
    On = 1


@dataclass
@scribe_model
class ModePacket:
    mode: Mode = scribe_field(order=0, type="enum", underlying="int32")
    extra: str = scribe_field(order=1, when="mode == On", default="")


@dataclass
@scribe_model
class NativePacket:
    amount: Decimal = scribe_field(order=0)
    id: uuid.UUID = scribe_field(order=1)


class DataclassAdapterTests(unittest.TestCase):
    def test_round_trip_instance(self):
        player = Player(health=250, name="Ada", pos=Vec(1, -2), scores=[1, 2, 300])
        data = serialize_dataclass(player)
        back = deserialize_dataclass(Player, data)
        self.assertIsInstance(back, Player)
        self.assertIsInstance(back.pos, Vec)
        self.assertEqual(back, player)

    def test_helpers_and_generic_api(self):
        player = Player(health=250, name="Ada", pos=Vec(1, -2), scores=[1, 2, 300])
        data = player.to_bytes()
        self.assertEqual(data, serialize_dataclass(player))
        self.assertEqual(Player.from_bytes(data), player)
        # Generic API accepts the decorated class directly.
        generic = deserialize(Player, data)
        self.assertIsInstance(generic, Player)
        self.assertEqual(generic, player)
        self.assertEqual(serialize(Player.__scribe_model__, player), data)

    def test_wire_bytes_match_define_model(self):
        from streamscribe import define_model
        twin = define_model("MyApp.Messages.Player", [
            {"name": "health", "order": 1, "type": "int16", "endian": "big"},
            {"name": "name", "order": 0, "type": "string"},
            {"name": "pos", "order": 2, "type": "model", "model": Vec.__scribe_model__},
            {"name": "scores", "order": 3, "type": "array", "element": {"type": "uint32"}},
            {"name": "active", "order": 4, "type": "bool"},
        ])
        player = Player(health=250, name="Ada", pos=Vec(1, -2), scores=[1, 2, 300])
        self.assertEqual(
            serialize(twin, {"health": 250, "name": "Ada", "pos": {"x": 1, "y": -2}, "scores": [1, 2, 300], "active": True}),
            serialize_dataclass(player),
        )

    def test_intenum_and_when(self):
        packet = ModePacket(mode=Mode.On, extra="yes")
        back = deserialize_dataclass(ModePacket, serialize_dataclass(packet))
        self.assertEqual(back.mode, Mode.On)
        self.assertEqual(back.extra, "yes")
        off = ModePacket(mode=Mode.Off, extra="yes")
        back_off = deserialize_dataclass(ModePacket, serialize_dataclass(off))
        self.assertEqual(back_off.extra, "")

    def test_native_types(self):
        value = NativePacket(amount=Decimal("9.9900"), id=uuid.UUID(int=7))
        back = deserialize_dataclass(NativePacket, serialize_dataclass(value))
        self.assertEqual(back, value)

    def test_decorator_accepts_either_order(self):
        # @scribe_model below @dataclass applies first (to the plain class);
        # the adapter reads its annotations directly and the outer
        # @dataclass generates __init__, so both orders work.
        @dataclass
        @scribe_model
        class InnerFirst:
            a: int = scribe_field(order=0, type="int32")

        @scribe_model
        @dataclass
        class OuterFirst:
            a: int = scribe_field(order=0, type="int32")

        self.assertEqual(
            serialize_dataclass(InnerFirst(a=3)),
            serialize_dataclass(OuterFirst(a=3)),
        )

    @unittest.skipUnless(sys.version_info >= (3, 10), "dataclass slots= requires Python 3.10+")
    def test_slots_dataclass(self):
        @dataclass(slots=True)
        @scribe_model
        class Slotted:
            a: int = scribe_field(order=0, type="int32")
            b: str = scribe_field(order=1)

        value = Slotted(a=4, b="x")
        back = deserialize_dataclass(Slotted, serialize_dataclass(value))
        self.assertEqual(back, value)
        self.assertFalse(hasattr(back, "__dict__"))

    def test_frozen_dataclass(self):
        @dataclass(frozen=True)
        @scribe_model
        class Frozen:
            a: int = scribe_field(order=0, type="int32")
            b: str = scribe_field(order=1, default="d")

        value = Frozen(a=9)
        back = deserialize_dataclass(Frozen, serialize_dataclass(value))
        self.assertEqual(back, value)

    @unittest.skipUnless(sys.version_info >= (3, 10), "dataclass kw_only= requires Python 3.10+")
    def test_kw_only_dataclass(self):
        @dataclass(kw_only=True)
        @scribe_model
        class KwOnly:
            a: int = scribe_field(order=0, type="int32")
            b: str = scribe_field(order=1)

        value = KwOnly(a=1, b="y")
        back = deserialize_dataclass(KwOnly, serialize_dataclass(value))
        self.assertEqual(back, value)

    def test_classvar_and_initvar_are_not_members(self):
        import dataclasses as _dc
        from typing import ClassVar

        @dataclass
        @scribe_model
        class WithExtras:
            a: int = scribe_field(order=0, type="int32")
            label: ClassVar[str] = "not serialized"
            temp: _dc.InitVar[int] = 0

            def __post_init__(self, temp):
                self.temp_seen = temp

        names = [f.name for f in WithExtras.__scribe_model__.fields]
        self.assertEqual(names, ["a"])
        back = deserialize_dataclass(WithExtras, WithExtras(a=2).to_bytes())
        self.assertEqual(back.a, 2)


if __name__ == "__main__":
    unittest.main()
