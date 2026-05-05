# (c) 2012-2014, Michael DeHaan <michael.dehaan@gmail.com>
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

import unittest
from unittest.mock import patch, MagicMock

from ansible.executor.plan import (
    generate_play_plan,
    PlayPlan,
    PlanBlock,
    PlanTask,
    RuntimeBoundaryType,
    _check_runtime_boundary,
)
from ansible.playbook import Playbook
from ansible.playbook.task import Task
from ansible import constants as C

from units.mock.loader import DictDataLoader
from units.mock.path import mock_unfrackpath_noop


class TestStructuredPlan(unittest.TestCase):

    def setUp(self):
        from ansible.utils import context_objects as co
        co.GlobalCLIArgs._Singleton__instance = None

    def tearDown(self):
        from ansible.utils import context_objects as co
        co.GlobalCLIArgs._Singleton__instance = None

    def _create_mock_hosts(self, count: int):
        hosts = []
        for i in range(count):
            host = MagicMock()
            host.name = host.get_name.return_value = f'host{i:02d}'
            hosts.append(host)
        return hosts

    def test_plan_module_defines_all_required_classes(self):
        import ansible.executor.plan as plan_module

        self.assertTrue(hasattr(plan_module, 'generate_play_plan'))
        self.assertTrue(hasattr(plan_module, 'PlayPlan'))
        self.assertTrue(hasattr(plan_module, 'PlanBlock'))
        self.assertTrue(hasattr(plan_module, 'PlanTask'))
        self.assertTrue(hasattr(plan_module, 'RuntimeBoundaryType'))
        self.assertTrue(hasattr(plan_module, '_check_runtime_boundary'))

        self.assertTrue(callable(plan_module.generate_play_plan))
        self.assertTrue(callable(plan_module._check_runtime_boundary))

    def test_play_compile_original_tasks_traversal(self):
        fake_loader = DictDataLoader({
            "test_play.yml": """
            - hosts: all
              gather_facts: false
              tasks:
              - name: task 1
                debug: msg="task 1"
              - name: task 2
                debug: msg="task 2"
              - name: task 3
                debug: msg="task 3"
            """,
        })

        mock_var_manager = MagicMock()
        mock_var_manager._fact_cache = dict()
        mock_var_manager.get_vars.return_value = dict()

        p = Playbook.load('test_play.yml', loader=fake_loader, variable_manager=mock_var_manager)
        play = p._entries[0]

        compiled_blocks = play.compile()
        self.assertGreater(len(compiled_blocks), 0)

        all_tasks_from_compile = []
        for block in compiled_blocks:
            all_tasks_from_compile.extend(block.get_tasks())

        user_tasks = [t for t in all_tasks_from_compile if not t.implicit]
        self.assertEqual(len(user_tasks), 3)

        hosts = self._create_mock_hosts(2)
        all_vars = {}

        plan = generate_play_plan(
            play=play,
            all_vars=all_vars,
            all_hosts=hosts,
            matched_hosts=hosts,
            only_tags=set(),
            skip_tags=set(),
        )

        self.assertIsInstance(plan, PlayPlan)
        self.assertGreater(len(plan.blocks), 0)

        all_plan_tasks = []
        for block in plan.blocks:
            self.assertIsInstance(block, PlanBlock)
            all_plan_tasks.extend(block.tasks)
            all_plan_tasks.extend(block.rescue)
            all_plan_tasks.extend(block.always)

        user_plan_tasks = [pt for pt in all_plan_tasks if not pt.task.implicit]
        self.assertEqual(len(user_plan_tasks), 3)

        task_names = [pt.task.name for pt in user_plan_tasks]
        self.assertIn("task 1", task_names)
        self.assertIn("task 2", task_names)
        self.assertIn("task 3", task_names)

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_tags_skip_tasks_preserved_with_skip_reason(self):
        fake_loader = DictDataLoader({
            "test_play.yml": """
            - hosts: all
              gather_facts: false
              tasks:
              - name: always run
                debug: msg="always"
                tags: ['always']
              - name: run with tag1
                debug: msg="tag1"
                tags: ['tag1']
              - name: run with tag2
                debug: msg="tag2"
                tags: ['tag2']
              - name: never run
                debug: msg="never"
                tags: ['never']
              - name: untagged task
                debug: msg="untagged"
            """,
        })

        mock_var_manager = MagicMock()
        mock_var_manager._fact_cache = dict()
        mock_var_manager.get_vars.return_value = dict()

        hosts = self._create_mock_hosts(3)

        p = Playbook.load('test_play.yml', loader=fake_loader, variable_manager=mock_var_manager)
        play = p._entries[0]

        all_vars = {}
        plan = generate_play_plan(
            play=play,
            all_vars=all_vars,
            all_hosts=hosts,
            matched_hosts=hosts,
            only_tags={'tag1'},
            skip_tags=set(),
        )

        all_plan_tasks = []
        for block in plan.blocks:
            all_plan_tasks.extend(block.tasks)
            all_plan_tasks.extend(block.rescue)
            all_plan_tasks.extend(block.always)

        user_plan_tasks = [pt for pt in all_plan_tasks if not pt.task.implicit]
        task_map = {pt.task.name: pt for pt in user_plan_tasks if pt.task.name}

        self.assertEqual(len(user_plan_tasks), 5)

        self.assertIn("always run", task_map)
        self.assertIsNone(task_map["always run"].skip_reason)

        self.assertIn("run with tag1", task_map)
        self.assertIsNone(task_map["run with tag1"].skip_reason)

        self.assertIn("run with tag2", task_map)
        self.assertIsNotNone(task_map["run with tag2"].skip_reason)
        self.assertIn("not included", task_map["run with tag2"].skip_reason.lower())

        self.assertIn("never run", task_map)
        self.assertIsNotNone(task_map["never run"].skip_reason)

        plan2 = generate_play_plan(
            play=play,
            all_vars=all_vars,
            all_hosts=hosts,
            matched_hosts=hosts,
            only_tags={'all'},
            skip_tags={'tag2'},
        )

        all_plan_tasks2 = []
        for block in plan2.blocks:
            all_plan_tasks2.extend(block.tasks)
            all_plan_tasks2.extend(block.rescue)
            all_plan_tasks2.extend(block.always)

        user_plan_tasks2 = [pt for pt in all_plan_tasks2 if not pt.task.implicit]
        task_map2 = {pt.task.name: pt for pt in user_plan_tasks2 if pt.task.name}

        self.assertIn("run with tag2", task_map2)
        self.assertIsNotNone(task_map2["run with tag2"].skip_reason)
        self.assertIn("excluded", task_map2["run with tag2"].skip_reason.lower())

    def test_inventory_limit_only_affects_matched_hosts(self):
        fake_loader = DictDataLoader({
            "test_play.yml": """
            - hosts: all
              gather_facts: false
              tasks:
              - name: test task
                debug: msg="test"
            """,
        })

        mock_var_manager = MagicMock()
        mock_var_manager._fact_cache = dict()
        mock_var_manager.get_vars.return_value = dict()

        all_hosts = self._create_mock_hosts(5)
        matched_hosts = all_hosts[:3]

        p = Playbook.load('test_play.yml', loader=fake_loader, variable_manager=mock_var_manager)
        play = p._entries[0]

        all_vars = {}
        plan = generate_play_plan(
            play=play,
            all_vars=all_vars,
            all_hosts=all_hosts,
            matched_hosts=matched_hosts,
        )

        self.assertEqual(len(plan.all_hosts), 5)
        self.assertEqual(len(plan.matched_hosts), 3)
        self.assertEqual(plan.matched_hosts, all_hosts[:3])

        all_plan_tasks = []
        for block in plan.blocks:
            all_plan_tasks.extend(block.tasks)

        user_plan_tasks = [pt for pt in all_plan_tasks if not pt.task.implicit]
        task_names = [pt.task.name for pt in user_plan_tasks]
        self.assertIn("test task", task_names)

    def test_check_runtime_boundary_internal_function(self):
        self.assertEqual(C._ACTION_ALL_INCLUDES, C._ACTION_INCLUDE_TASKS + C._ACTION_INCLUDE_ROLE)
        self.assertNotIn('import_tasks', C._ACTION_ALL_INCLUDES)
        self.assertNotIn('import_role', C._ACTION_ALL_INCLUDES)

        mock_task_include_tasks = MagicMock(spec=Task)
        mock_task_include_tasks.action = 'include_tasks'
        is_boundary, rtype = _check_runtime_boundary(mock_task_include_tasks)
        self.assertTrue(is_boundary)
        self.assertEqual(rtype, RuntimeBoundaryType.DYNAMIC_INCLUDE)

        mock_task_include_role = MagicMock(spec=Task)
        mock_task_include_role.action = 'include_role'
        is_boundary, rtype = _check_runtime_boundary(mock_task_include_role)
        self.assertTrue(is_boundary)
        self.assertEqual(rtype, RuntimeBoundaryType.DYNAMIC_INCLUDE)

    def test_when_loop_dynamic_include_mark_runtime_boundary(self):
        fake_loader = DictDataLoader({
            "test_play.yml": """
            - hosts: all
              gather_facts: false
              tasks:
              - name: conditional task
                debug: msg="conditional"
                when: some_var == "value"
              - name: loop task
                debug: msg="{{ item }}"
                loop:
                  - item1
                  - item2
              - name: include task
                include_tasks: other_tasks.yml
              - name: include role
                include_role:
                  name: some_role
              - name: normal task
                debug: msg="normal"
            """,
        })

        mock_var_manager = MagicMock()
        mock_var_manager._fact_cache = dict()
        mock_var_manager.get_vars.return_value = dict()

        hosts = self._create_mock_hosts(2)

        p = Playbook.load('test_play.yml', loader=fake_loader, variable_manager=mock_var_manager)
        play = p._entries[0]

        all_vars = {'some_var': 'value'}
        plan = generate_play_plan(
            play=play,
            all_vars=all_vars,
            all_hosts=hosts,
            matched_hosts=hosts,
        )

        all_plan_tasks = []
        for block in plan.blocks:
            all_plan_tasks.extend(block.tasks)

        user_plan_tasks = [pt for pt in all_plan_tasks if not pt.task.implicit]
        task_map = {pt.task.name: pt for pt in user_plan_tasks if pt.task.name}

        self.assertIn("conditional task", task_map)
        self.assertTrue(task_map["conditional task"].is_runtime_boundary)
        self.assertEqual(task_map["conditional task"].runtime_type, RuntimeBoundaryType.CONDITIONAL)

        self.assertIn("loop task", task_map)
        self.assertTrue(task_map["loop task"].is_runtime_boundary)
        self.assertEqual(task_map["loop task"].runtime_type, RuntimeBoundaryType.LOOP)

        self.assertIn("include task", task_map)
        self.assertTrue(task_map["include task"].is_runtime_boundary)
        self.assertEqual(task_map["include task"].runtime_type, RuntimeBoundaryType.DYNAMIC_INCLUDE)

        self.assertIn("include role", task_map)
        self.assertTrue(task_map["include role"].is_runtime_boundary)
        self.assertEqual(task_map["include role"].runtime_type, RuntimeBoundaryType.DYNAMIC_INCLUDE)

        self.assertIn("normal task", task_map)
        self.assertFalse(task_map["normal task"].is_runtime_boundary)
        self.assertIsNone(task_map["normal task"].runtime_type)

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_include_tasks_dynamic_include(self):
        fake_loader = DictDataLoader({
            "test_play.yml": """
            - hosts: all
              gather_facts: false
              tasks:
              - name: before include
                debug: msg="before"
              - name: include some tasks
                include_tasks: included.yml
              - name: after include
                debug: msg="after"
            """,
        })

        mock_var_manager = MagicMock()
        mock_var_manager._fact_cache = dict()
        mock_var_manager.get_vars.return_value = dict()

        hosts = self._create_mock_hosts(2)

        p = Playbook.load('test_play.yml', loader=fake_loader, variable_manager=mock_var_manager)
        play = p._entries[0]

        all_vars = {}
        plan = generate_play_plan(
            play=play,
            all_vars=all_vars,
            all_hosts=hosts,
            matched_hosts=hosts,
        )

        all_plan_tasks = []
        for block in plan.blocks:
            all_plan_tasks.extend(block.tasks)

        user_plan_tasks = [pt for pt in all_plan_tasks if not pt.task.implicit]
        task_names = [pt.task.name for pt in user_plan_tasks]

        self.assertIn("before include", task_names)
        self.assertIn("include some tasks", task_names)
        self.assertIn("after include", task_names)

        include_task = next((pt for pt in user_plan_tasks if pt.task.name == "include some tasks"), None)
        self.assertIsNotNone(include_task)
        self.assertTrue(include_task.is_runtime_boundary)
        self.assertEqual(include_task.runtime_type, RuntimeBoundaryType.DYNAMIC_INCLUDE)

    def test_no_host_level_get_vars_called(self):
        fake_loader = DictDataLoader({
            "test_play.yml": """
            - hosts: all
              gather_facts: false
              tasks:
              - name: test task
                debug: msg="test"
            """,
        })

        mock_var_manager = MagicMock()
        fact_cache = {}
        mock_var_manager._fact_cache = fact_cache
        mock_var_manager.get_vars.return_value = dict()

        hosts = self._create_mock_hosts(3)

        p = Playbook.load('test_play.yml', loader=fake_loader, variable_manager=mock_var_manager)
        play = p._entries[0]

        mock_var_manager.reset_mock()
        mock_var_manager._fact_cache = fact_cache
        mock_var_manager.get_vars.return_value = dict()

        all_vars = {}
        plan = generate_play_plan(
            play=play,
            all_vars=all_vars,
            all_hosts=hosts,
            matched_hosts=hosts,
        )

        host_level_calls = []
        for call_args in mock_var_manager.get_vars.call_args_list:
            kwargs = call_args[1] if call_args[1] else {}
            if 'host' in kwargs:
                host_level_calls.append(call_args)

        self.assertEqual(len(host_level_calls), 0,
                         "Host-level get_vars should not be called during plan generation")

    def test_no_task_queue_manager_created(self):
        fake_loader = DictDataLoader({
            "test_play.yml": """
            - hosts: all
              gather_facts: false
              tasks:
              - name: test task
                debug: msg="test"
            """,
        })

        mock_var_manager = MagicMock()
        mock_var_manager._fact_cache = dict()
        mock_var_manager.get_vars.return_value = dict()

        hosts = self._create_mock_hosts(2)

        with patch('ansible.executor.task_queue_manager.TaskQueueManager') as mock_tqm:
            p = Playbook.load('test_play.yml', loader=fake_loader, variable_manager=mock_var_manager)
            play = p._entries[0]

            all_vars = {}
            plan = generate_play_plan(
                play=play,
                all_vars=all_vars,
                all_hosts=hosts,
                matched_hosts=hosts,
            )

            mock_tqm.assert_not_called()

    def test_no_fact_cache_modified(self):
        fake_loader = DictDataLoader({
            "test_play.yml": """
            - hosts: all
              gather_facts: false
              tasks:
              - name: test task
                debug: msg="test"
            """,
        })

        mock_var_manager = MagicMock()
        fact_cache = {}
        mock_var_manager._fact_cache = fact_cache
        mock_var_manager.get_vars.return_value = dict()

        hosts = self._create_mock_hosts(2)

        p = Playbook.load('test_play.yml', loader=fake_loader, variable_manager=mock_var_manager)
        play = p._entries[0]

        all_vars = {}
        plan = generate_play_plan(
            play=play,
            all_vars=all_vars,
            all_hosts=hosts,
            matched_hosts=hosts,
        )

        self.assertEqual(len(fact_cache), 0, "Fact cache should not be modified during plan generation")

    def test_full_plan_generation_scenario(self):
        fake_loader = DictDataLoader({
            "test_play.yml": """
            - hosts: all
              gather_facts: false
              tasks:
              - name: pre task
                debug: msg="pre"
                tags: ['pre']
              - name: main task with when
                debug: msg="main"
                when: x == 1
                tags: ['main']
              - name: skipped by tags
                debug: msg="skipped"
                tags: ['skipped']
              - name: include some tasks
                include_tasks: included.yml
                tags: ['include']
            """,
        })

        mock_var_manager = MagicMock()
        mock_var_manager._fact_cache = dict()
        mock_var_manager.get_vars.return_value = dict()

        all_hosts = self._create_mock_hosts(5)
        matched_hosts = all_hosts[:3]

        p = Playbook.load('test_play.yml', loader=fake_loader, variable_manager=mock_var_manager)
        play = p._entries[0]

        all_vars = {'x': 1}
        plan = generate_play_plan(
            play=play,
            all_vars=all_vars,
            all_hosts=all_hosts,
            matched_hosts=matched_hosts,
            only_tags={'pre', 'main', 'include'},
            skip_tags={'skipped'},
        )

        self.assertEqual(len(plan.all_hosts), 5)
        self.assertEqual(len(plan.matched_hosts), 3)

        all_plan_tasks = []
        for block in plan.blocks:
            all_plan_tasks.extend(block.tasks)

        user_plan_tasks = [pt for pt in all_plan_tasks if not pt.task.implicit]
        task_map = {pt.task.name: pt for pt in user_plan_tasks if pt.task.name}

        self.assertIn("pre task", task_map)
        self.assertIsNone(task_map["pre task"].skip_reason)
        self.assertFalse(task_map["pre task"].is_runtime_boundary)

        self.assertIn("main task with when", task_map)
        self.assertIsNone(task_map["main task with when"].skip_reason)
        self.assertTrue(task_map["main task with when"].is_runtime_boundary)
        self.assertEqual(task_map["main task with when"].runtime_type, RuntimeBoundaryType.CONDITIONAL)

        self.assertIn("skipped by tags", task_map)
        self.assertIsNotNone(task_map["skipped by tags"].skip_reason)

        self.assertIn("include some tasks", task_map)
        self.assertIsNone(task_map["include some tasks"].skip_reason)
        self.assertTrue(task_map["include some tasks"].is_runtime_boundary)
        self.assertEqual(task_map["include some tasks"].runtime_type, RuntimeBoundaryType.DYNAMIC_INCLUDE)


if __name__ == '__main__':
    unittest.main()
