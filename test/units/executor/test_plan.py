# (c) 2025 Ansible Project
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import annotations

import unittest
from unittest.mock import patch, MagicMock

from ansible.executor.plan import (
    PlaybookPlanner,
    TaskStatus,
    PlanTask,
    PlanBlock,
    PlayPlan,
)
from ansible.playbook import Play
from ansible.vars.manager import VariableManager

from units.mock.loader import DictDataLoader
from units.mock.path import mock_unfrackpath_noop


class TestPlaybookPlanner(unittest.TestCase):

    def setUp(self):
        self.loader = DictDataLoader({
            '/etc/ansible/roles/test_role/tasks/main.yml': """
                - name: role task 1
                  debug:
                    msg: "hello from role"
                - name: role task 2
                  shell: echo "role task 2"
                  tags:
                    - role_tag
            """,
            '/etc/ansible/roles/test_role/tasks/included.yml': """
                - name: included task 1
                  debug:
                    msg: "included task"
                - name: included task 2
                  shell: echo "included task 2"
            """,
            '/etc/ansible/roles/test_role/vars/main.yml': """
                role_var: test_value
            """,
            '/etc/ansible/roles/other_role/tasks/main.yml': """
                - name: other role task
                  debug:
                    msg: "other role"
            """,
        })
        self.var_manager = VariableManager(loader=self.loader)

    def tearDown(self):
        pass

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_import_role_static_expansion_with_role_info(self):
        """Test that import_role statically expands tasks with correct role information."""
        play = Play.load(dict(
            name="test play",
            hosts=['foo'],
            gather_facts=False,
            tasks=[
                {'import_role': 'name=test_role'}
            ]
        ), loader=self.loader, variable_manager=self.var_manager)

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
        )
        play_plan = planner.plan_play(play)

        all_tasks = planner.get_all_tasks(play_plan)
        role_tasks = [t for t in all_tasks if t.role_name == 'test_role']

        self.assertGreater(len(role_tasks), 0, "Should have tasks from test_role")

        for task in role_tasks:
            self.assertIsNotNone(task.role_name, "Each role task should have role_name set")
            self.assertEqual(task.role_name, 'test_role', "Role name should be 'test_role'")
            self.assertFalse(task.is_dynamic_include, "import_role tasks should not be marked as dynamic include")

        task_names = [t.task.name for t in role_tasks if t.task.name]
        self.assertIn('role task 1', task_names, "Should have 'role task 1'")
        self.assertIn('role task 2', task_names, "Should have 'role task 2'")

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_include_role_dynamic_include_marker(self):
        """Test that include_role is marked as dynamic_include and not expanded."""
        play = Play.load(dict(
            name="test play",
            hosts=['foo'],
            gather_facts=False,
            tasks=[
                {'include_role': 'name=test_role'}
            ]
        ), loader=self.loader, variable_manager=self.var_manager)

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
        )
        play_plan = planner.plan_play(play)

        dynamic_includes = planner.get_dynamic_includes(play_plan)

        self.assertEqual(len(dynamic_includes), 1, "Should have exactly one dynamic include")

        include_task = dynamic_includes[0]
        self.assertTrue(include_task.is_dynamic_include, "Should be marked as dynamic include")
        self.assertEqual(include_task.include_type, 'include_role', "Include type should be 'include_role'")
        self.assertEqual(include_task.status, TaskStatus.DYNAMIC_INCLUDE, "Status should be DYNAMIC_INCLUDE")
        self.assertIn('Dynamic include', include_task.skip_reason or '', "Should have skip reason explaining dynamic include")

        all_tasks = planner.get_all_tasks(play_plan)
        role_tasks = [t for t in all_tasks if t.role_name == 'test_role' and not t.is_dynamic_include]
        self.assertEqual(len(role_tasks), 0, "Role tasks should not be expanded for include_role")

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_import_tasks_static_expansion(self):
        """Test that import_tasks statically expands tasks."""
        self.loader = DictDataLoader({
            'test_play.yml': """
            - hosts: all
              gather_facts: false
              tasks:
                - import_tasks: included_tasks.yml
            """,
            'included_tasks.yml': """
            - name: imported task 1
              debug:
                msg: "imported task 1"
            - name: imported task 2
              shell: echo "imported task 2"
            """,
        })
        self.var_manager = VariableManager(loader=self.loader)

        play = Play.load(dict(
            name="test play",
            hosts=['foo'],
            gather_facts=False,
            tasks=[
                {'import_tasks': 'included_tasks.yml'}
            ]
        ), loader=self.loader, variable_manager=self.var_manager)

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
        )
        play_plan = planner.plan_play(play)

        all_tasks = planner.get_all_tasks(play_plan)

        imported_tasks = [t for t in all_tasks if t.task.name and 'imported task' in t.task.name]
        self.assertEqual(len(imported_tasks), 2, "Should have 2 imported tasks")

        task_names = [t.task.name for t in imported_tasks]
        self.assertIn('imported task 1', task_names)
        self.assertIn('imported task 2', task_names)

        for task in imported_tasks:
            self.assertFalse(task.is_dynamic_include, "import_tasks should not be dynamic include")

    def test_include_tasks_dynamic_include_marker(self):
        """Test that include_tasks is marked as dynamic_include and not expanded."""
        self.loader = DictDataLoader({
            'included_tasks.yml': """
            - name: included task 1
              debug:
                msg: "included task 1"
            """,
        })
        self.var_manager = VariableManager(loader=self.loader)

        play = Play.load(dict(
            name="test play",
            hosts=['foo'],
            gather_facts=False,
            tasks=[
                {'include_tasks': 'included_tasks.yml'}
            ]
        ), loader=self.loader, variable_manager=self.var_manager)

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
        )
        play_plan = planner.plan_play(play)

        dynamic_includes = planner.get_dynamic_includes(play_plan)

        self.assertEqual(len(dynamic_includes), 1, "Should have exactly one dynamic include")

        include_task = dynamic_includes[0]
        self.assertTrue(include_task.is_dynamic_include, "Should be marked as dynamic include")
        self.assertEqual(include_task.include_type, 'include_tasks', "Include type should be 'include_tasks'")
        self.assertEqual(include_task.status, TaskStatus.DYNAMIC_INCLUDE, "Status should be DYNAMIC_INCLUDE")

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_tags_skip_reason_recording(self):
        """Test that tasks skipped by tags are preserved with skip_reason."""
        play = Play.load(dict(
            name="test play",
            hosts=['foo'],
            gather_facts=False,
            tasks=[
                {'name': 'task with tag', 'debug': {'msg': 'test'}, 'tags': ['my_tag']},
                {'name': 'task without tag', 'debug': {'msg': 'test2'}},
            ]
        ), loader=self.loader, variable_manager=self.var_manager)

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
            only_tags=['other_tag'],
        )
        play_plan = planner.plan_play(play)

        all_tasks = planner.get_all_tasks(play_plan)
        skipped_tasks = planner.get_skipped_tasks(play_plan)

        self.assertGreater(len(skipped_tasks), 0, "Should have some skipped tasks")

        for task in skipped_tasks:
            self.assertEqual(task.status, TaskStatus.SKIPPED_TAGS, "Status should be SKIPPED_TAGS")
            self.assertIsNotNone(task.skip_reason, "Should have skip_reason set")
            self.assertIn('tags', task.skip_reason.lower(), "Skip reason should mention tags")

        all_task_names = [t.task.name for t in all_tasks if t.task.name]
        self.assertIn('task with tag', all_task_names, "Skipped task should still be in all_tasks")
        self.assertIn('task without tag', all_task_names, "All tasks should be preserved")

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_skip_tags_skipping(self):
        """Test that tasks matching skip_tags are skipped with reason."""
        play = Play.load(dict(
            name="test play",
            hosts=['foo'],
            gather_facts=False,
            tasks=[
                {'name': 'task to skip', 'debug': {'msg': 'test'}, 'tags': ['skip_me']},
                {'name': 'task to keep', 'debug': {'msg': 'test2'}},
            ]
        ), loader=self.loader, variable_manager=self.var_manager)

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
            skip_tags=['skip_me'],
        )
        play_plan = planner.plan_play(play)

        skipped_tasks = planner.get_skipped_tasks(play_plan)

        self.assertEqual(len(skipped_tasks), 1, "Should have exactly one skipped task")

        skipped_task = skipped_tasks[0]
        self.assertEqual(skipped_task.task.name, 'task to skip', "Should skip the correct task")
        self.assertEqual(skipped_task.status, TaskStatus.SKIPPED_TAGS, "Status should be SKIPPED_TAGS")
        self.assertIn('skip_me', skipped_task.skip_reason or '', "Skip reason should mention the tag")

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_matched_hosts_assignment(self):
        """Test that matched_hosts is correctly assigned to tasks."""
        play = Play.load(dict(
            name="test play",
            hosts=['web', 'db'],
            gather_facts=False,
            tasks=[
                {'name': 'test task', 'debug': {'msg': 'test'}},
            ]
        ), loader=self.loader, variable_manager=self.var_manager)

        inventory_hosts = ['web01', 'web02', 'db01']

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
        )
        play_plan = planner.plan_play(play, inventory_hosts=inventory_hosts)

        all_tasks = planner.get_all_tasks(play_plan)

        for task in all_tasks:
            if task.task.name == 'test task':
                self.assertEqual(task.matched_hosts, inventory_hosts, "Should have correct matched_hosts")

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_role_tasks_from_play_roles_section(self):
        """Test that tasks from roles in play's roles section have correct role info."""
        play = Play.load(dict(
            name="test play",
            hosts=['foo'],
            gather_facts=False,
            roles=['test_role'],
            tasks=[
                {'name': 'play task', 'debug': {'msg': 'play task'}},
            ]
        ), loader=self.loader, variable_manager=self.var_manager)

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
        )
        play_plan = planner.plan_play(play)

        role_tasks = planner.get_role_tasks(play_plan, 'test_role')
        self.assertGreater(len(role_tasks), 0, "Should have tasks from test_role")

        for task in role_tasks:
            self.assertEqual(task.role_name, 'test_role', "Role name should be 'test_role'")
            self.assertIsNotNone(task.role_path, "Role path should be set")

        play_tasks = [t for t in planner.get_all_tasks(play_plan) if t.task.name == 'play task']
        self.assertEqual(len(play_tasks), 1, "Should have play task")
        self.assertIsNone(play_tasks[0].role_name, "Play task should not have role_name")

    @patch('ansible.playbook.role.definition.unfrackpath', mock_unfrackpath_noop)
    def test_multiple_roles_distinction(self):
        """Test that tasks from different roles have correct role information."""
        play = Play.load(dict(
            name="test play",
            hosts=['foo'],
            gather_facts=False,
            roles=['test_role', 'other_role'],
        ), loader=self.loader, variable_manager=self.var_manager)

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
        )
        play_plan = planner.plan_play(play)

        test_role_tasks = planner.get_role_tasks(play_plan, 'test_role')
        other_role_tasks = planner.get_role_tasks(play_plan, 'other_role')

        self.assertGreater(len(test_role_tasks), 0, "Should have tasks from test_role")
        self.assertGreater(len(other_role_tasks), 0, "Should have tasks from other_role")

        for task in test_role_tasks:
            self.assertEqual(task.role_name, 'test_role')

        for task in other_role_tasks:
            self.assertEqual(task.role_name, 'other_role')

    def test_play_plan_to_dict(self):
        """Test that PlayPlan can be converted to dict."""
        play = Play.load(dict(
            name="test play",
            hosts=['foo'],
            gather_facts=False,
            tasks=[
                {'name': 'test task', 'debug': {'msg': 'test'}},
            ]
        ), loader=self.loader, variable_manager=self.var_manager)

        planner = PlaybookPlanner(
            variable_manager=self.var_manager,
            loader=self.loader,
        )
        play_plan = planner.plan_play(play)

        plan_dict = play_plan.to_dict()

        self.assertIn('play_name', plan_dict)
        self.assertIn('hosts', plan_dict)
        self.assertIn('blocks', plan_dict)
        self.assertIn('all_tasks', plan_dict)
        self.assertEqual(plan_dict['play_name'], 'test play')

    def test_plan_task_to_dict(self):
        """Test that PlanTask can be converted to dict."""
        mock_task = MagicMock()
        mock_task.get_name.return_value = 'test task'
        mock_task.action = 'debug'
        mock_task.tags = ['test']
        mock_task.when = []
        mock_task.loop = None

        plan_task = PlanTask(
            task=mock_task,
            status=TaskStatus.PENDING,
            role_name='test_role',
            matched_hosts=['host1', 'host2'],
        )

        task_dict = plan_task.to_dict()

        self.assertIn('name', task_dict)
        self.assertIn('action', task_dict)
        self.assertIn('status', task_dict)
        self.assertIn('role_name', task_dict)
        self.assertIn('tags', task_dict)
        self.assertIn('when', task_dict)
        self.assertIn('loop', task_dict)
        self.assertEqual(task_dict['name'], 'test task')
        self.assertEqual(task_dict['role_name'], 'test_role')
        self.assertEqual(task_dict['status'], 'pending')


if __name__ == '__main__':
    unittest.main()
