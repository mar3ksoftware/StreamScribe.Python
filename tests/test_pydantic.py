"""Tests for the pydantic adapter (@scribe_pydantic_model). Skipped when
pydantic is not installed; install with `pip install streamscribe[pydantic]`."""

import importlib.util
import typing
import unittest
from enum import IntEnum

if importlib.util.find_spec("pydantic") is None:  # pragma: no cover
    raise unittest.SkipTest("pydantic not installed")

from pydantic import BaseModel, Field  # noqa: E402

from streamscribe import (  # noqa: E402
    deserialize_pydantic,
    scribe_pydantic_model,
    serialize_pydantic,
)


class Mode(IntEnum):
    Off = 0
    On = 1


@scribe_pydantic_model
class Vec(BaseModel):
    x: int = Field(json_schema_extra={"streamscribe": {"order": 0, "type": "int32"}})
    y: int = Field(default=5, json_schema_extra={"streamscribe": {"order": 1, "type": "int32"}})


@scribe_pydantic_model(name="Player")
class Player(BaseModel):
    name: str = Field(json_schema_extra={"streamscribe": {"order": 0}})
    health: int = Field(json_schema_extra={"streamscribe": {"order": 1, "type": "int16", "endian": "big"}})
    pos: Vec = Field(json_schema_extra={"streamscribe": {"order": 2}})
    mode: Mode = Field(default=Mode.Off, json_schema_extra={"streamscribe": {"order": 3, "type": "enum"}})
    trailing: int = Field(default=0, json_schema_extra={"streamscribe": {"order": 4, "type": "int32", "optional": True}})


@scribe_pydantic_model
class Team(BaseModel):
    captain: typing.Optional[Vec] = Field(default=None, json_schema_extra={"streamscribe": {"order": 0}})
    members: list[Vec] = Field(default_factory=list, json_schema_extra={"streamscribe": {"order": 1}})


class PydanticAdapterTests(unittest.TestCase):
    def test_round_trip(self):
        value = Player(name="Ada", health=87, pos=Vec(x=1), mode=Mode.On, trailing=3)
        back = deserialize_pydantic(Player, serialize_pydantic(value))
        self.assertIsInstance(back, Player)
        self.assertIsInstance(back.pos, Vec)
        self.assertEqual(back.name, "Ada")
        self.assertEqual(back.health, 87)
        self.assertEqual(back.pos.x, 1)
        self.assertEqual(back.pos.y, 5)
        self.assertEqual(back.mode, Mode.On)
        self.assertEqual(back.trailing, 3)

    def test_attached_helpers_and_defaults(self):
        value = Player(name="Bo", health=1, pos=Vec(x=2, y=3))
        back = Player.from_bytes(value.to_bytes())
        self.assertEqual(back.pos.y, 3)
        self.assertEqual(back.mode, Mode.Off)
        # Trailing optional written with its value (0 here); bytes that end
        # early fill type defaults on read instead (golden G6 covers that).
        self.assertEqual(back.trailing, 0)

    def test_nested_optional_and_list_of_models(self):
        value = Team(captain=Vec(x=9), members=[Vec(x=1), Vec(x=2, y=7)])
        back = deserialize_pydantic(Team, serialize_pydantic(value))
        self.assertIsInstance(back.captain, Vec)
        self.assertEqual(back.captain.x, 9)
        self.assertEqual(len(back.members), 2)
        self.assertTrue(all(isinstance(m, Vec) for m in back.members))
        self.assertEqual(back.members[1].y, 7)

    def test_equal_bytes_to_dataclass_form(self):
        import dataclasses

        from streamscribe import scribe_field, scribe_model

        @dataclasses.dataclass
        @scribe_model
        class VecDc:
            x: int = scribe_field(order=0, type="int32")
            y: int = scribe_field(order=1, type="int32", default=5)

        @dataclasses.dataclass
        @scribe_model(name="Player")
        class PlayerDc:
            name: str = scribe_field(order=0)
            health: int = scribe_field(order=1, type="int16", endian="big")
            pos: VecDc = scribe_field(order=2)
            mode: Mode = scribe_field(order=3, type="enum", default=Mode.Off)
            trailing: int = scribe_field(order=4, type="int32", optional=True, default=0)

        pd = Player(name="Ada", health=87, pos=Vec(x=1), mode=Mode.On, trailing=3)
        dc = PlayerDc(name="Ada", health=87, pos=VecDc(x=1), mode=Mode.On, trailing=3)
        self.assertEqual(serialize_pydantic(pd), dc.to_bytes())


if __name__ == "__main__":
    unittest.main()
