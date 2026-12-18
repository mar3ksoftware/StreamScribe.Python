"""Tests for the @scribe_model dataclass adapter (the [ScribeSerializable] analogue)."""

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
        # @scribe_model below @dataclass applies first: the adapter makes the
        # class a dataclass itself, so both orders work.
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


if __name__ == "__main__":
    unittest.main()
