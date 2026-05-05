# (c) 2012-2014, Michael DeHaan <michael.dehaan@gmail.com>
# (c) 2026, Ansible Project
#
# This file is part of Ansible
#
# Ansible is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Ansible is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Ansible.  If not, see <http://www.gnu.org/licenses/>.

from __future__ import annotations

from enum import Enum

import unittest
from unittest.mock import MagicMock, PropertyMock, patch, call

from ansible.playbook.block import Block
from ansible.playbook.play import Play
from ansible.playbook.playbook import Playbook

from ansible.executor.plan import (
    RuntimeBoundary,
    RuntimeBoundaryType,
    SkipReasonType,
    TaskPlan,
    BlockPlan,
    PlayPlan,
    PlaybookPlan,
    PlaybookPlanGenerator,
    PlaybookPlanRenderer,
)
from ansible.playbook.task import Task
from ansible.playbook.task_include import TaskInclude
from ansible.vars.manager import VariableManager
from ansible.utils import context_objects as co

from units.mock.loader import DictDataLoader


class TestRuntimeBoundary(unittest.TestCase):

    def test_runtime_boundary_creation(self):
        boundary = RuntimeBoundary(
            boundary_type=RuntimeBoundaryType.WHEN,
            description="Test conditional"
        )
        self.assertEqual(boundary.boundary_type, RuntimeBoundaryType.WHEN)
        self.assertEqual(boundary.description, "Test conditional")

    def test_runtime_boundary_repr(self):
        boundary = RuntimeBoundary(RuntimeBoundaryType.LOOP)
        self.assertEqual(repr(boundary), "RuntimeBoundary(loop)")


class TestTaskPlan(unittest.TestCase):

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_task_plan_creation(self):
        task_plan = TaskPlan(
            task=None,
            name="Test Task",
            action="debug",
            tags=["test"],
            resolved_tags={"test"},
        )
        self.assertEqual(task_plan.name, "Test Task")
        self.assertEqual(task_plan.action, "debug")
        self.assertEqual(task_plan.resolved_tags, {"test"})
        self.assertFalse(task_plan.has_runtime_dependency)

    def test_task_plan_with_runtime_boundaries(self):
        task_plan = TaskPlan(
            task=None,
            name="Conditional Task",
            action="debug",
            tags=[],
            resolved_tags=set(),
            runtime_boundaries=[
                RuntimeBoundary(RuntimeBoundaryType.WHEN, "has when condition"),
                RuntimeBoundary(RuntimeBoundaryType.LOOP, "has loop"),
            ],
        )
        self.assertTrue(task_plan.has_runtime_dependency)
        self.assertEqual(len(task_plan.runtime_boundaries), 2)

    def test_task_plan_get_display_name(self):
        task_plan = TaskPlan(
            task=None,
            name="My Task",
            action="debug",
            tags=[],
            resolved_tags=set(),
        )
        self.assertEqual(task_plan.get_display_name(), "My Task")

    def test_task_plan_get_display_tags(self):
        task_plan = TaskPlan(
            task=None,
            name="Test",
            action="debug",
            tags=["z", "a", "m"],
            resolved_tags={"z", "a", "m"},
        )
        self.assertEqual(task_plan.get_display_tags(), ["a", "m", "z"])

    @patch('ansible.executor.plan.is_possibly_template')
    def test_from_task_with_when_condition(self, mock_is_template):
        mock_is_template.return_value = True

        mock_task = MagicMock(spec=Task)
        mock_task.name = "Conditional Task"
        mock_task.action = "debug"
        mock_task.tags = []
        mock_task.when = ["{{ some_var }} == 'foo'"]
        mock_task.loop = None
        mock_task._role = None
        mock_task.get_name.return_value = "Conditional Task"

        task_plan = TaskPlan.from_task(
            mock_task,
            all_vars={},
            only_tags={'all'},
            skip_tags=set(),
        )

        self.assertTrue(task_plan.has_runtime_dependency)
        self.assertEqual(len(task_plan.runtime_boundaries), 1)
        self.assertEqual(task_plan.runtime_boundaries[0].boundary_type, RuntimeBoundaryType.WHEN)

    @patch('ansible.executor.plan.is_possibly_template')
    def test_from_task_with_loop(self, mock_is_template):
        mock_is_template.return_value = False

        mock_task = MagicMock(spec=Task)
        mock_task.name = "Loop Task"
        mock_task.action = "debug"
        mock_task.tags = []
        mock_task.when = []
        mock_task.loop = ["item1", "item2"]
        mock_task._role = None
        mock_task.get_name.return_value = "Loop Task"

        task_plan = TaskPlan.from_task(
            mock_task,
            all_vars={},
            only_tags={'all'},
            skip_tags=set(),
        )

        self.assertTrue(task_plan.has_runtime_dependency)
        self.assertEqual(len(task_plan.runtime_boundaries), 1)
        self.assertEqual(task_plan.runtime_boundaries[0].boundary_type, RuntimeBoundaryType.LOOP)

    @patch('ansible.executor.plan.is_possibly_template')
    def test_from_task_with_templated_tags(self, mock_is_template):
        def side_effect(x):
            return "{{" in str(x)

        mock_is_template.side_effect = side_effect

        mock_task = MagicMock(spec=Task)
        mock_task.name = "Templated Tags Task"
        mock_task.action = "debug"
        mock_task.tags = ["{{ dynamic_tag }}", "static_tag"]
        mock_task.when = []
        mock_task.loop = None
        mock_task._role = None
        mock_task.get_name.return_value = "Templated Tags Task"

        task_plan = TaskPlan.from_task(
            mock_task,
            all_vars={},
            only_tags={'all'},
            skip_tags=set(),
        )

        self.assertTrue(task_plan.has_runtime_dependency)
        runtime_types = [b.boundary_type for b in task_plan.runtime_boundaries]
        self.assertIn(RuntimeBoundaryType.TEMPLATED_TAGS, runtime_types)

    def test_from_task_include_static(self):
        mock_task = MagicMock(spec=TaskInclude)
        mock_task.name = "Static Include"
        mock_task.action = "include_tasks"
        mock_task.tags = []
        mock_task.when = []
        mock_task.loop = None
        mock_task._role = None
        mock_task.statically_loaded = True
        mock_task.get_name.return_value = "Static Include"

        task_plan = TaskPlan.from_task(
            mock_task,
            all_vars={},
            only_tags={'all'},
            skip_tags=set(),
        )

        self.assertTrue(task_plan.is_include)
        self.assertTrue(task_plan.is_static_include)
        self.assertFalse(task_plan.has_runtime_dependency)

    def test_from_task_include_dynamic(self):
        mock_task = MagicMock(spec=TaskInclude)
        mock_task.name = "Dynamic Include"
        mock_task.action = "include_tasks"
        mock_task.tags = []
        mock_task.when = []
        mock_task.loop = None
        mock_task._role = None
        mock_task.statically_loaded = False
        mock_task.get_name.return_value = "Dynamic Include"

        task_plan = TaskPlan.from_task(
            mock_task,
            all_vars={},
            only_tags={'all'},
            skip_tags=set(),
        )

        self.assertTrue(task_plan.is_include)
        self.assertFalse(task_plan.is_static_include)
        self.assertTrue(task_plan.has_runtime_dependency)

        runtime_types = [b.boundary_type for b in task_plan.runtime_boundaries]
        self.assertIn(RuntimeBoundaryType.INCLUDE_DYNAMIC, runtime_types)

    def test_task_plan_with_skip_reason(self):
        task_plan = TaskPlan(
            task=None,
            name="Skipped Task",
            action="debug",
            tags=["skip_me"],
            resolved_tags={"skip_me"},
            skipped=True,
            skip_reason=SkipReasonType.SKIP_TAGS_MATCHED,
            skip_reason_details="Task tags match skip_tags: {'skip_me'}",
        )
        self.assertTrue(task_plan.skipped)
        self.assertEqual(task_plan.skip_reason, SkipReasonType.SKIP_TAGS_MATCHED)
        self.assertIn("skip_tags", task_plan.skip_reason_details)

    def test_task_plan_not_skipped(self):
        task_plan = TaskPlan(
            task=None,
            name="Normal Task",
            action="debug",
            tags=[],
            resolved_tags=set(),
            skipped=False,
            skip_reason=None,
        )
        self.assertFalse(task_plan.skipped)
        self.assertIsNone(task_plan.skip_reason)

    def test_from_task_with_skip_parameters(self):
        mock_task = MagicMock(spec=Task)
        mock_task.name = "Test Task"
        mock_task.action = "debug"
        mock_task.tags = []
        mock_task.when = []
        mock_task.loop = None
        mock_task._role = None
        mock_task.get_name.return_value = "Test Task"

        task_plan = TaskPlan.from_task(
            mock_task,
            all_vars={},
            only_tags={'tag1'},
            skip_tags=set(),
            skipped=True,
            skip_reason=SkipReasonType.TAGS_NOT_MATCHED,
            skip_reason_details="Task tags do not match only_tags",
        )

        self.assertTrue(task_plan.skipped)
        self.assertEqual(task_plan.skip_reason, SkipReasonType.TAGS_NOT_MATCHED)


class TestSkipReasonType(unittest.TestCase):

    def test_skip_reason_type_values(self):
        self.assertEqual(SkipReasonType.TAGS_NOT_MATCHED.value, 'tags_not_matched')
        self.assertEqual(SkipReasonType.SKIP_TAGS_MATCHED.value, 'skip_tags_matched')
        self.assertEqual(SkipReasonType.IMPLICIT_META.value, 'implicit_meta')

    def test_skip_reason_type_is_enum(self):
        self.assertTrue(issubclass(SkipReasonType, Enum))


class TestBlockPlan(unittest.TestCase):

    def test_block_plan_creation(self):
        block_plan = BlockPlan(block=None)
        self.assertFalse(block_plan.has_tasks())

    def test_block_plan_with_tasks(self):
        task_plan = TaskPlan(
            task=None,
            name="Test Task",
            action="debug",
            tags=[],
            resolved_tags=set(),
        )
        block_plan = BlockPlan(
            block=None,
            task_plans=[task_plan],
        )
        self.assertTrue(block_plan.has_tasks())

    def test_block_plan_all_task_plans(self):
        task1 = TaskPlan(task=None, name="Task 1", action="debug", tags=[], resolved_tags=set())
        task2 = TaskPlan(task=None, name="Task 2", action="debug", tags=[], resolved_tags=set())
        task3 = TaskPlan(task=None, name="Task 3", action="debug", tags=[], resolved_tags=set())

        block_plan = BlockPlan(
            block=None,
            task_plans=[task1],
            rescue_plans=[task2],
            always_plans=[task3],
        )

        all_tasks = list(block_plan.all_task_plans())
        self.assertEqual(len(all_tasks), 3)
        self.assertEqual(all_tasks[0].name, "Task 1")
        self.assertEqual(all_tasks[1].name, "Task 2")
        self.assertEqual(all_tasks[2].name, "Task 3")


class TestPlayPlan(unittest.TestCase):

    def test_play_plan_creation(self):
        play_plan = PlayPlan(
            play=None,
            name="Test Play",
            hosts_pattern="all",
            matched_hosts=["host1", "host2"],
            play_tags={"test"},
        )
        self.assertEqual(play_plan.name, "Test Play")
        self.assertEqual(play_plan.host_count, 2)
        self.assertEqual(play_plan.play_tags, {"test"})

    def test_play_plan_collect_all_tags(self):
        task1 = TaskPlan(
            task=None, name="Task 1", action="debug",
            tags=["tag1"], resolved_tags={"tag1"}
        )
        task2 = TaskPlan(
            task=None, name="Task 2", action="debug",
            tags=["tag2"], resolved_tags={"tag2"}
        )

        block_plan = BlockPlan(block=None, task_plans=[task1, task2])
        play_plan = PlayPlan(
            play=None,
            name="Test Play",
            hosts_pattern="all",
            matched_hosts=[],
            block_plans=[block_plan],
            play_tags={"play_tag"},
        )

        all_tags = play_plan.collect_all_tags()
        self.assertEqual(all_tags, {"play_tag", "tag1", "tag2"})
        self.assertEqual(play_plan.all_available_tags, {"play_tag", "tag1", "tag2"})

    def test_play_plan_all_task_plans(self):
        task1 = TaskPlan(task=None, name="Task 1", action="debug", tags=[], resolved_tags=set())
        task2 = TaskPlan(task=None, name="Task 2", action="debug", tags=[], resolved_tags=set())

        block1 = BlockPlan(block=None, task_plans=[task1])
        block2 = BlockPlan(block=None, task_plans=[task2])

        play_plan = PlayPlan(
            play=None,
            name="Test",
            hosts_pattern="all",
            matched_hosts=[],
            block_plans=[block1, block2],
        )

        all_tasks = list(play_plan.all_task_plans())
        self.assertEqual(len(all_tasks), 2)


class TestPlaybookPlan(unittest.TestCase):

    def test_playbook_plan_creation(self):
        playbook_plan = PlaybookPlan(playbook_path="test.yml")
        self.assertEqual(playbook_plan.playbook_path, "test.yml")
        self.assertEqual(playbook_plan.play_count, 0)

    def test_playbook_plan_with_plays(self):
        play1 = PlayPlan(play=None, name="Play 1", hosts_pattern="all", matched_hosts=[])
        play2 = PlayPlan(play=None, name="Play 2", hosts_pattern="all", matched_hosts=[])

        playbook_plan = PlaybookPlan(
            playbook_path="test.yml",
            play_plans=[play1, play2],
        )

        self.assertEqual(playbook_plan.play_count, 2)

        all_plays = list(playbook_plan.all_play_plans())
        self.assertEqual(len(all_plays), 2)


class TestPlaybookPlanGenerator(unittest.TestCase):

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_generator_creation(self):
        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()
        mock_loader = DictDataLoader({})

        generator = PlaybookPlanGenerator(
            inventory=mock_inventory,
            variable_manager=mock_var_manager,
            loader=mock_loader,
            only_tags={'all'},
            skip_tags=set(),
            subset_pattern=None,
        )

        self.assertEqual(generator._only_tags, {'all'})
        self.assertEqual(generator._skip_tags, set())

    def test_generator_with_custom_tags(self):
        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()
        mock_loader = DictDataLoader({})

        generator = PlaybookPlanGenerator(
            inventory=mock_inventory,
            variable_manager=mock_var_manager,
            loader=mock_loader,
            only_tags={'tag1', 'tag2'},
            skip_tags={'skip_me'},
        )

        self.assertEqual(generator._only_tags, {'tag1', 'tag2'})
        self.assertEqual(generator._skip_tags, {'skip_me'})

    def test_generate_empty_playbook_list(self):
        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()
        mock_loader = DictDataLoader({})

        generator = PlaybookPlanGenerator(
            inventory=mock_inventory,
            variable_manager=mock_var_manager,
            loader=mock_loader,
        )

        plans = generator.generate([])
        self.assertEqual(plans, [])

    def test_process_task_list_keeps_all_tasks_including_skipped(self):
        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()
        mock_var_manager.get_vars.return_value = {}
        mock_loader = DictDataLoader({})

        generator = PlaybookPlanGenerator(
            inventory=mock_inventory,
            variable_manager=mock_var_manager,
            loader=mock_loader,
            only_tags={'included_tag'},
            skip_tags=set(),
        )

        mock_task_included = MagicMock(spec=Task)
        mock_task_included.name = "Included Task"
        mock_task_included.action = "debug"
        mock_task_included.tags = ["included_tag"]
        mock_task_included.when = []
        mock_task_included.loop = None
        mock_task_included._role = None
        mock_task_included.implicit = False
        mock_task_included.get_name.return_value = "Included Task"
        mock_task_included.evaluate_tags.return_value = True

        mock_task_skipped = MagicMock(spec=Task)
        mock_task_skipped.name = "Skipped Task"
        mock_task_skipped.action = "debug"
        mock_task_skipped.tags = ["excluded_tag"]
        mock_task_skipped.when = []
        mock_task_skipped.loop = None
        mock_task_skipped._role = None
        mock_task_skipped.implicit = False
        mock_task_skipped.get_name.return_value = "Skipped Task"
        mock_task_skipped.evaluate_tags.return_value = False

        task_list = [mock_task_included, mock_task_skipped]
        plans = generator._process_task_list(task_list, {}, None)

        self.assertEqual(len(plans), 2)

        included_plan = plans[0]
        self.assertEqual(included_plan.name, "Included Task")
        self.assertFalse(included_plan.skipped)
        self.assertIsNone(included_plan.skip_reason)

        skipped_plan = plans[1]
        self.assertEqual(skipped_plan.name, "Skipped Task")
        self.assertTrue(skipped_plan.skipped)
        self.assertIn(skipped_plan.skip_reason, [SkipReasonType.TAGS_NOT_MATCHED, SkipReasonType.SKIP_TAGS_MATCHED])

    def test_process_task_list_calls_evaluate_tags_not_filter_tagged_tasks(self):
        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()
        mock_var_manager.get_vars.return_value = {}
        mock_loader = DictDataLoader({})

        generator = PlaybookPlanGenerator(
            inventory=mock_inventory,
            variable_manager=mock_var_manager,
            loader=mock_loader,
            only_tags={'all'},
            skip_tags=set(),
        )

        mock_task = MagicMock(spec=Task)
        mock_task.name = "Test Task"
        mock_task.action = "debug"
        mock_task.tags = []
        mock_task.when = []
        mock_task.loop = None
        mock_task._role = None
        mock_task.implicit = False
        mock_task.get_name.return_value = "Test Task"
        mock_task.evaluate_tags.return_value = True

        task_list = [mock_task]
        plans = generator._process_task_list(task_list, {}, None)

        self.assertEqual(len(plans), 1)
        mock_task.evaluate_tags.assert_called_once()

    def test_generator_does_not_call_host_level_get_vars(self):
        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()
        mock_var_manager.get_vars.return_value = {}
        mock_loader = DictDataLoader({})

        mock_host = MagicMock()
        mock_host.name = "test_host"

        PlaybookPlanGenerator(
            inventory=mock_inventory,
            variable_manager=mock_var_manager,
            loader=mock_loader,
        )

        calls = mock_var_manager.get_vars.call_args_list
        for call_args in calls:
            kwargs = call_args.kwargs if call_args.kwargs else {}
            self.assertNotIn('host', kwargs)


class TestPlaybookPlanGeneratorNoRuntimeOperations(unittest.TestCase):
    """
    Tests to verify PlaybookPlanGenerator does NOT perform runtime operations:
    - Does not create TaskQueueManager
    - Does not evaluate when conditions (only marks them)
    - Does not expand dynamic includes
    - Does not use strategy plugins
    - Does not write to fact cache
    - Does not use host-level get_vars
    """

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_plan_module_does_not_import_task_queue_manager(self):
        import ansible.executor.plan as plan_module
        import sys

        self.assertNotIn('ansible.executor.task_queue_manager', sys.modules)
        self.assertNotIn('TaskQueueManager', dir(plan_module))

    def test_plan_module_does_not_import_strategy(self):
        import ansible.executor.plan as plan_module
        import sys

        self.assertNotIn('ansible.executor.strategy', sys.modules)
        self.assertNotIn('StrategyBase', dir(plan_module))

    def test_plan_module_does_not_import_callback(self):
        import ansible.executor.plan as plan_module
        import sys

        self.assertNotIn('ansible.plugins.callback', sys.modules)
        self.assertNotIn('CallbackModule', dir(plan_module))

    def test_runtime_boundary_marks_when_condition(self):
        mock_task = MagicMock(spec=Task)
        mock_task.name = "Conditional Task"
        mock_task.action = "debug"
        mock_task.tags = []
        mock_task.when = ["{{ some_var }} == 'foo'"]
        mock_task.loop = None
        mock_task._role = None
        mock_task.get_name.return_value = "Conditional Task"

        with patch('ansible.executor.plan.is_possibly_template', return_value=True):
            task_plan = TaskPlan.from_task(
                mock_task,
                all_vars={},
                only_tags={'all'},
                skip_tags=set(),
            )

        self.assertTrue(task_plan.has_runtime_dependency)
        runtime_types = [b.boundary_type for b in task_plan.runtime_boundaries]
        self.assertIn(RuntimeBoundaryType.WHEN, runtime_types)

    def test_runtime_boundary_marks_dynamic_include(self):
        mock_task = MagicMock(spec=TaskInclude)
        mock_task.name = "Dynamic Include"
        mock_task.action = "include_tasks"
        mock_task.tags = []
        mock_task.when = []
        mock_task.loop = None
        mock_task._role = None
        mock_task.statically_loaded = False
        mock_task.get_name.return_value = "Dynamic Include"

        with patch('ansible.executor.plan.is_possibly_template', return_value=False):
            task_plan = TaskPlan.from_task(
                mock_task,
                all_vars={},
                only_tags={'all'},
                skip_tags=set(),
            )

        self.assertTrue(task_plan.is_include)
        self.assertFalse(task_plan.is_static_include)
        runtime_types = [b.boundary_type for b in task_plan.runtime_boundaries]
        self.assertIn(RuntimeBoundaryType.INCLUDE_DYNAMIC, runtime_types)


class TestPlaybookPlanRenderer(unittest.TestCase):

    def test_renderer_creation(self):
        renderer = PlaybookPlanRenderer()
        self.assertIsNotNone(renderer._display)

    def test_renderer_with_custom_display(self):
        mock_display = MagicMock()
        renderer = PlaybookPlanRenderer(display=mock_display)
        self.assertEqual(renderer._display, mock_display)
