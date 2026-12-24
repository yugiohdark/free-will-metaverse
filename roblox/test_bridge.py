"""Offline logic/syntax checks; MOCK engine, NOT a Roblox integration test.
Run: uv run --no-project --with lupa python roblox/test_bridge.py
No network, credentials, AWS calls, publishing or rendering in these tests.
"""

from pathlib import Path
import copy
import json
import unittest
from typing import Any
from lupa import LuaRuntime

ROOT = Path(__file__).resolve().parents[1]
MOCK_ENGINE = r"""
local methods = {}
local meta = {
    __index = function(self, key)
        if key == "Parent" then return rawget(self, "_parent") end
        return methods[key]
    end,
    __newindex = function(self, key, value)
        if key ~= "Parent" then rawset(self, key, value); return end
        local old = rawget(self, "_parent")
        if old then
            for i, child in ipairs(old._children) do
                if child == self then table.remove(old._children, i); break end
            end
        end
        rawset(self, "_parent", value)
        if value then table.insert(value._children, self) end
    end
}
function methods:IsA(class) return self.ClassName == class end
function methods:SetAttribute(k, v) self._attributes[k] = v end
function methods:GetAttribute(k) return self._attributes[k] end
function methods:GetChildren() return self._children end
function methods:Destroy()
    while #self._children > 0 do self._children[1]:Destroy() end
    self.Parent = nil
    self.Destroyed = true
end
Instance = {new=function(class)
    return setmetatable({ClassName=class, _children={}, _attributes={}}, meta)
end}
Vector3 = {new=function(x,y,z)
    if FAIL_BUILD then error("mock property failure") end
    return {X=x,Y=y,Z=z}
end}
Color3 = {fromRGB=function(r,g,b) return {R=r,G=g,B=b} end}
Enum = {Material={}, PartType={}}
for _, k in ipairs({"Wood","Slate","Glass","Neon","Grass","Sand","SmoothPlastic"}) do
    Enum.Material[k] = k
end
for _, k in ipairs({"Block","Ball","Cylinder"}) do Enum.PartType[k] = k end
"""

PART = {
    "id": "beacon",
    "owner": "keeper",
    "position": [0, 5, 0],
    "size": [4, 10, 4],
    "color": [255, 210, 120],
    "material": "Wood",
    "shape": "Block",
}


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.lua: Any = LuaRuntime(unpack_returned_tuples=True)
        self.lua.execute(MOCK_ENGINE)
        self.module = self.lua.execute((ROOT / "roblox/SnapshotReconciler.luau").read_text())
        self.root = self.lua.globals().Instance.new("Folder")
        self.state = self.module.new(self.root, "elsewhere")

    def snapshot(self, revision=1, parts=None):
        return {
            "world_id": "elsewhere",
            "revision": revision,
            "parts": [copy.deepcopy(PART)] if parts is None else parts,
        }

    def apply(self, snapshot):
        return self.state.apply(self.state, self.lua.table_from(snapshot, recursive=True))

    def test_reconcile_replace_remove_and_empty(self):
        self.assertEqual(self.apply(self.snapshot()), (True, "applied"))
        old = self.state.current
        part = old.GetChildren(old)[1]
        self.assertTrue(part.Anchored)
        self.assertFalse(part.CanCollide)
        self.assertEqual(part.GetAttribute(part, "ElsewhereOwner"), "keeper")
        replacement = copy.deepcopy(PART)
        replacement.update(id="new", owner="visitor", material="Neon", shape="Ball")
        self.assertEqual(self.apply(self.snapshot(2, [replacement])), (True, "applied"))
        self.assertTrue(old.Destroyed)
        self.assertEqual(self.state.current.GetChildren(self.state.current)[1].Name, "new")
        self.assertEqual(self.apply(self.snapshot(3, [])), (True, "applied"))
        self.assertEqual(len(self.state.current.GetChildren(self.state.current)), 0)
        self.assertEqual(self.root.GetAttribute(self.root, "PartCount"), 0)

    def test_same_and_stale_revisions(self):
        self.apply(self.snapshot(5))
        self.assertEqual(self.apply(self.snapshot(5)), (True, "unchanged"))
        self.assertEqual(self.apply(self.snapshot(4)), (False, "stale"))
        self.assertEqual(self.state.revision, 5)

    def test_invalid_snapshots_preserve_scene(self):
        self.apply(self.snapshot())
        old = self.state.current
        invalid = []
        for field, value in [
            ("world_id", "other"),
            ("revision", -1),
            ("revision", float("nan")),
            ("revision", 1.5),
            ("parts", "bad"),
            ("parts", {"x": PART}),
            ("parts", [PART, PART]),
        ]:
            row = self.snapshot(2)
            row[field] = value
            invalid.append(row)
        for field, value in [
            ("id", "../x"),
            ("owner", ""),
            ("id", "x" * 65),
            ("position", [float("inf"), 0, 0]),
            ("position", [10001, 0, 0]),
            ("size", [0, 2, 2]),
            ("color", [0.5, 0, 0]),
            ("color", [256, 0, 0]),
            ("size", [2, 2]),
            ("material", "Exploit"),
            ("shape", "Script"),
        ]:
            row = self.snapshot(2)
            row["parts"][0][field] = value
            invalid.append(row)
        for row in invalid:
            with self.subTest(row=row):
                self.assertFalse(self.apply(row)[0])
                self.assertEqual(self.state.revision, 1)
                self.assertIsNone(old.Destroyed)

    def test_cap_and_sparse_arrays(self):
        parts = [dict(PART, id=f"p{i}") for i in range(1001)]
        self.assertEqual(self.apply(self.snapshot(parts=parts)), (False, "parts"))
        sparse = self.snapshot(parts={1: PART, 3: dict(PART, id="second")})
        self.assertEqual(self.apply(sparse), (False, "parts"))

    def test_failed_build_preserves_previous_and_cleans_staging(self):
        self.apply(self.snapshot())
        self.lua.globals().FAIL_BUILD = True
        self.assertEqual(self.apply(self.snapshot(2)), (False, "build"))
        self.assertEqual(self.state.revision, 1)
        self.assertEqual(len(self.root.GetChildren(self.root)), 1)
        self.lua.globals().FAIL_BUILD = False
        self.assertEqual(self.apply(self.snapshot(2)), (True, "applied"))

    def test_unrelated_objects_untouched(self):
        other = self.lua.globals().Instance.new("Part")
        other.Parent = self.root
        self.apply(self.snapshot())
        self.apply(self.snapshot(2, []))
        self.assertIsNone(other.Destroyed)
        self.assertEqual(len(self.root.GetChildren(self.root)), 2)

    def test_all_luau_files_compile_as_lua_subset(self):
        compiler = self.lua.eval("function(source) local f, err = load(source); return f ~= nil, err end")
        files = sorted((ROOT / "roblox").glob("*.luau"))
        self.assertEqual(len(files), 4)
        for path in files:
            with self.subTest(file=path.name):
                ok, error = compiler(path.read_text())
                self.assertTrue(ok, error)

    def test_policy_is_only_scoped_nonstreaming_invoke(self):
        policy = json.loads((ROOT / "deploy/bedrock-policy.json").read_text())
        self.assertEqual(policy["Version"], "2012-10-17")
        for statement in policy["Statement"]:
            self.assertIn(statement["Action"], {"bedrock:InvokeModel", "bedrock:CountTokens"})
            resources = statement["Resource"]
            for arn in [resources] if isinstance(resources, str) else resources:
                self.assertTrue(arn.startswith("arn:aws:bedrock:"))
                self.assertNotIn("*", arn)
        count = [s for s in policy["Statement"] if s["Action"] == "bedrock:CountTokens"]
        self.assertEqual(len(count), 1)
        self.assertIn(":foundation-model/", count[0]["Resource"])
        model = next(
            s for s in policy["Statement"] if s["Sid"] == "InvokeOnlySelectedModelThroughSelectedProfile"
        )
        self.assertIn("bedrock:InferenceProfileArn", model["Condition"]["StringEquals"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
