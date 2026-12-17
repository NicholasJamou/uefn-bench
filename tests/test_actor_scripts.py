"""Exercise the actual embedded editor scripts against a minimal Unreal API."""
import ast
import asyncio
import json
from types import SimpleNamespace

from uefn_bench.project import PLACE, REMOVE


def run_script(source, devices, unreal, call_tool):
    # UEFN permits top-level await and returns the final expression.
    tree = ast.parse(source % json.dumps(devices))
    tree.body[-1] = ast.Assign(targets=[ast.Name(id='result', ctx=ast.Store())],
                               value=tree.body[-1].value)
    code = compile(ast.fix_missing_locations(tree), '<editor script>', 'exec', ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    scope = dict(unreal=unreal, call_tool=call_tool)
    task = eval(code, scope)
    if task is not None:
        asyncio.run(task)
    return json.loads(scope['result'])


class Actor:
    def __init__(self, path, label):
        self.path, self.label, self.tags = path, label, ['original-tag']

    def get_path_name(self): return self.path
    def get_actor_label(self): return self.label
    def actor_has_tag(self, tag): return tag in self.tags
    def set_actor_label(self, label): self.label = label
    def modify(self): pass
    def set_actor_hidden_in_game(self, hidden): pass
    def set_actor_enable_collision(self, enabled): pass


def test_real_removal_requires_tag_and_confirmed_path():
    actors = []
    sub = SimpleNamespace(get_all_level_actors=lambda: actors, destroy_actor=actors.remove)
    unreal = SimpleNamespace(
        EditorActorSubsystem=object, get_editor_subsystem=lambda _: sub,
        find_object=lambda _, path: next(a for a in actors if a.path == path),
        Name=str, Vector=tuple_args, Rotator=tuple_args, Transform=tuple_args,
        EditorLoadingAndSavingUtils=SimpleNamespace(save_dirty_packages=lambda *_: True),
    )

    async def spawn(tool, **kw):
        actors.append(Actor('/world/test', kw['name']))
        return {'refPath': actors[-1].path}

    device = dict(label='test', owner='unique-token', at=[0, 0, 0], values={}, refs={})
    device['class'] = 'device_class'
    result = run_script(PLACE, [device], unreal, spawn)
    assert actors[0].tags == ['original-tag', 'unique-token']
    duplicate = Actor('/world/copy', 'test')
    duplicate.tags = actors[0].tags.copy()
    replacement = Actor('/world/test', 'test')
    actors.extend([duplicate, replacement])
    actors[0].label = 'renamed'
    record = dict(owner=device['owner'], path=result['placed'][0])
    assert run_script(REMOVE, [record], unreal, spawn) == {'left': []}
    assert actors == [duplicate, replacement]


def tuple_args(*args):
    return args
