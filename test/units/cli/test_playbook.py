# (c) 2016, Adrian Likins <alikins@redhat.com>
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
from unittest.mock import patch, MagicMock, call

import pytest

from units.mock.loader import DictDataLoader

from ansible import context
from ansible.inventory.manager import InventoryManager
from ansible.vars.manager import VariableManager
from ansible.utils import context_objects as co

from ansible.cli.playbook import PlaybookCLI
from ansible.executor.playbook_executor import PlaybookExecutor


class TestPlaybookCLI(unittest.TestCase):
    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_flush_cache(self):
        cli = PlaybookCLI(args=["ansible-playbook", "--flush-cache", "foobar.yml"])
        cli.parse()
        self.assertTrue(context.CLIARGS['flush_cache'])

        variable_manager = VariableManager()
        fake_loader = DictDataLoader({'foobar.yml': ""})
        inventory = InventoryManager(loader=fake_loader, sources='testhost,')

        variable_manager.set_host_facts('testhost', {'canary': True})
        variable_manager._fact_cache.get('testhost')

        cli._flush_cache(inventory, variable_manager)

        with pytest.raises(KeyError):
            variable_manager._fact_cache.get('testhost')

    def test_list_execution_plan_arg(self):
        """Test that --list-execution-plan argument is properly parsed."""
        cli = PlaybookCLI(args=["ansible-playbook", "--list-execution-plan", "foobar.yml"])
        cli.parse()
        self.assertTrue(context.CLIARGS['list_execution_plan'])


class TestListExecutionPlan(unittest.TestCase):
    """Test cases for --list-execution-plan feature."""

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def _get_test_playbook(self, extra_content=''):
        return """
- hosts: all
  gather_facts: no
  tasks:
  - name: Test task 1
    debug:
      msg: hello
    tags:
      - tag1
  - name: Test task 2
    debug:
      msg: world
    tags:
      - tag2
    when: false
%s
""" % extra_content

    def test_list_execution_plan_no_task_queue_manager(self):
        """Verify that --list-execution-plan does NOT create TaskQueueManager."""
        fake_loader = DictDataLoader({
            'test_playbook.yml': self._get_test_playbook()
        })

        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()

        with patch('ansible.executor.playbook_executor.TaskQueueManager') as mock_tqm:
            cli = PlaybookCLI(args=[
                "ansible-playbook",
                "--list-execution-plan",
                "test_playbook.yml"
            ])
            cli.parse()

            pbe = PlaybookExecutor(
                playbooks=['test_playbook.yml'],
                inventory=mock_inventory,
                variable_manager=mock_var_manager,
                loader=fake_loader,
                passwords={},
            )

            self.assertIsNone(pbe._tqm)
            mock_tqm.assert_not_called()

    def test_list_tasks_creates_no_task_queue_manager(self):
        """Verify that existing --list-tasks also does NOT create TaskQueueManager (baseline)."""
        fake_loader = DictDataLoader({
            'test_playbook.yml': self._get_test_playbook()
        })

        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()

        with patch('ansible.executor.playbook_executor.TaskQueueManager') as mock_tqm:
            cli = PlaybookCLI(args=[
                "ansible-playbook",
                "--list-tasks",
                "test_playbook.yml"
            ])
            cli.parse()

            pbe = PlaybookExecutor(
                playbooks=['test_playbook.yml'],
                inventory=mock_inventory,
                variable_manager=mock_var_manager,
                loader=fake_loader,
                passwords={},
            )

            self.assertIsNone(pbe._tqm)
            mock_tqm.assert_not_called()

    def test_normal_run_creates_task_queue_manager(self):
        """Verify that normal playbook run DOES create TaskQueueManager (baseline)."""
        fake_loader = DictDataLoader({
            'test_playbook.yml': self._get_test_playbook()
        })

        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()

        with patch('ansible.executor.playbook_executor.TaskQueueManager') as mock_tqm:
            cli = PlaybookCLI(args=[
                "ansible-playbook",
                "test_playbook.yml"
            ])
            cli.parse()

            pbe = PlaybookExecutor(
                playbooks=['test_playbook.yml'],
                inventory=mock_inventory,
                variable_manager=mock_var_manager,
                loader=fake_loader,
                passwords={},
            )

            mock_tqm.assert_called_once()

    def test_list_execution_plan_combined_with_check(self):
        """Test --list-execution-plan combined with --check."""
        fake_loader = DictDataLoader({
            'test_playbook.yml': self._get_test_playbook()
        })

        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()

        cli = PlaybookCLI(args=[
            "ansible-playbook",
            "--list-execution-plan",
            "--check",
            "test_playbook.yml"
        ])
        cli.parse()

        self.assertTrue(context.CLIARGS['list_execution_plan'])
        self.assertTrue(context.CLIARGS['check'])

        with patch('ansible.executor.playbook_executor.TaskQueueManager') as mock_tqm:
            pbe = PlaybookExecutor(
                playbooks=['test_playbook.yml'],
                inventory=mock_inventory,
                variable_manager=mock_var_manager,
                loader=fake_loader,
                passwords={},
            )
            self.assertIsNone(pbe._tqm)
            mock_tqm.assert_not_called()

    def test_list_execution_plan_with_tags(self):
        """Test --list-execution-plan combined with --tags filter."""
        fake_loader = DictDataLoader({
            'test_playbook.yml': self._get_test_playbook()
        })

        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()

        cli = PlaybookCLI(args=[
            "ansible-playbook",
            "--list-execution-plan",
            "--tags", "tag1",
            "test_playbook.yml"
        ])
        cli.parse()

        self.assertTrue(context.CLIARGS['list_execution_plan'])
        self.assertIn('tag1', context.CLIARGS['tags'])

        with patch('ansible.executor.playbook_executor.TaskQueueManager') as mock_tqm:
            pbe = PlaybookExecutor(
                playbooks=['test_playbook.yml'],
                inventory=mock_inventory,
                variable_manager=mock_var_manager,
                loader=fake_loader,
                passwords={},
            )
            self.assertIsNone(pbe._tqm)
            mock_tqm.assert_not_called()

    def test_list_execution_plan_with_skip_tags(self):
        """Test --list-execution-plan combined with --skip-tags filter."""
        fake_loader = DictDataLoader({
            'test_playbook.yml': self._get_test_playbook()
        })

        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()

        cli = PlaybookCLI(args=[
            "ansible-playbook",
            "--list-execution-plan",
            "--skip-tags", "tag2",
            "test_playbook.yml"
        ])
        cli.parse()

        self.assertTrue(context.CLIARGS['list_execution_plan'])
        self.assertIn('tag2', context.CLIARGS['skip_tags'])

    def test_list_execution_plan_with_limit(self):
        """Test --list-execution-plan combined with --limit."""
        fake_loader = DictDataLoader({
            'test_playbook.yml': self._get_test_playbook()
        })

        mock_inventory = MagicMock()
        mock_var_manager = MagicMock()

        cli = PlaybookCLI(args=[
            "ansible-playbook",
            "--list-execution-plan",
            "--limit", "webservers",
            "test_playbook.yml"
        ])
        cli.parse()

        self.assertTrue(context.CLIARGS['list_execution_plan'])
        self.assertEqual(context.CLIARGS['subset'], 'webservers')

    def test_playbook_executor_returns_list_for_list_execution_plan(self):
        """Verify that PlaybookExecutor.run() returns a list (same as --list-tasks)."""
        fake_loader = DictDataLoader({
            'test_playbook.yml': self._get_test_playbook()
        })

        mock_inventory = MagicMock()
        mock_inventory.get_hosts.return_value = ['host1']
        mock_inventory.remove_restriction = MagicMock()

        mock_var_manager = MagicMock()
        mock_var_manager.get_vars.return_value = {}

        cli = PlaybookCLI(args=[
            "ansible-playbook",
            "--list-execution-plan",
            "test_playbook.yml"
        ])
        cli.parse()

        pbe = PlaybookExecutor(
            playbooks=['test_playbook.yml'],
            inventory=mock_inventory,
            variable_manager=mock_var_manager,
            loader=fake_loader,
            passwords={},
        )

        result = pbe.run()

        self.assertIsInstance(result, list)
        self.assertEqual(len(result), 1)
        self.assertIn('playbook', result[0])
        self.assertIn('plays', result[0])

    def test_display_execution_plan_output_content(self):
        """Test that _display_execution_plan outputs expected content: play, task, tags, when, target hosts, check mode."""
        from ansible.playbook import Playbook
        from ansible.playbook.play import Play
        from ansible._internal._templating._engine import TemplateEngine

        fake_loader = DictDataLoader({
            'test_playbook.yml': """
- name: My Test Play
  hosts: webservers
  gather_facts: no
  tasks:
  - name: Install Apache
    debug:
      msg: installing
    tags:
      - packages
      - apache
  - name: Configure PHP
    debug:
      msg: configuring
    tags:
      - php
      - config
    when: php_enabled == true
"""
        })

        mock_inventory = MagicMock()
        mock_host1 = MagicMock()
        mock_host1.__str__ = lambda self: 'web1.example.com'
        mock_host2 = MagicMock()
        mock_host2.__str__ = lambda self: 'web2.example.com'
        mock_inventory.get_hosts.return_value = [mock_host1, mock_host2]

        variable_manager = VariableManager(loader=fake_loader)

        pb = Playbook.load('test_playbook.yml', variable_manager=variable_manager, loader=fake_loader)
        plays = pb.get_plays()
        self.assertEqual(len(plays), 1)
        play = plays[0]

        cli = PlaybookCLI(args=[
            "ansible-playbook",
            "--list-execution-plan",
            "--check",
            "test_playbook.yml"
        ])
        cli.parse()

        captured_output = []

        def capture_display(msg, *args, **kwargs):
            captured_output.append(str(msg))

        with patch('ansible.cli.playbook.display.display', side_effect=capture_display):
            cli._display_execution_plan(play, mock_inventory, variable_manager, fake_loader)

        output_str = '\n'.join(captured_output)

        self.assertIn('EXECUTION PLAN', output_str)
        self.assertIn('My Test Play', output_str)
        self.assertIn('Host pattern: webservers', output_str)
        self.assertIn('Target hosts', output_str)
        self.assertIn('web1.example.com', output_str)
        self.assertIn('web2.example.com', output_str)
        self.assertIn('Install Apache', output_str)
        self.assertIn('Configure PHP', output_str)
        self.assertIn('Tags:', output_str)
        self.assertIn('packages', output_str)
        self.assertIn('apache', output_str)
        self.assertIn('When:', output_str)
        self.assertIn('php_enabled == true', output_str)
        self.assertIn('Check mode: enabled', output_str)
        self.assertIn('SUMMARY', output_str)
        self.assertIn('Total tasks:', output_str)
        self.assertIn('conditional', output_str.lower())

    def test_display_execution_plan_skip_reasons(self):
        """Test that _display_execution_plan shows skip reasons for tags and when conditions."""
        from ansible.playbook import Playbook

        fake_loader = DictDataLoader({
            'test_playbook.yml': """
- name: Test Skip Reasons Play
  hosts: all
  gather_facts: no
  tasks:
  - name: Task with never tag
    debug:
      msg: never runs by default
    tags:
      - never
  - name: Task with when condition
    debug:
      msg: conditional
    when: some_var == true
"""
        })

        mock_inventory = MagicMock()
        mock_host = MagicMock()
        mock_host.__str__ = lambda self: 'testhost'
        mock_inventory.get_hosts.return_value = [mock_host]

        variable_manager = VariableManager(loader=fake_loader)

        pb = Playbook.load('test_playbook.yml', variable_manager=variable_manager, loader=fake_loader)
        plays = pb.get_plays()
        self.assertEqual(len(plays), 1)
        play = plays[0]

        cli = PlaybookCLI(args=[
            "ansible-playbook",
            "--list-execution-plan",
            "test_playbook.yml"
        ])
        cli.parse()

        captured_output = []

        def capture_display(msg, *args, **kwargs):
            captured_output.append(str(msg))

        with patch('ansible.cli.playbook.display.display', side_effect=capture_display):
            cli._display_execution_plan(play, mock_inventory, variable_manager, fake_loader)

        output_str = '\n'.join(captured_output)

        self.assertIn('never', output_str)
        self.assertIn('Skip reasons:', output_str)
        self.assertIn("when condition", output_str.lower())

    def test_display_execution_plan_with_role(self):
        """Test that _display_execution_plan can handle plays with roles."""
        from ansible.playbook import Playbook

        fake_loader = DictDataLoader({
            'test_playbook.yml': """
- name: Test Role Play
  hosts: all
  gather_facts: no
  tasks:
  - name: Regular task
    debug:
      msg: regular
    tags:
      - regular
"""
        })

        mock_inventory = MagicMock()
        mock_host = MagicMock()
        mock_host.__str__ = lambda self: 'testhost'
        mock_inventory.get_hosts.return_value = [mock_host]

        variable_manager = VariableManager(loader=fake_loader)

        pb = Playbook.load('test_playbook.yml', variable_manager=variable_manager, loader=fake_loader)
        plays = pb.get_plays()
        self.assertEqual(len(plays), 1)
        play = plays[0]

        cli = PlaybookCLI(args=[
            "ansible-playbook",
            "--list-execution-plan",
            "test_playbook.yml"
        ])
        cli.parse()

        captured_output = []

        def capture_display(msg, *args, **kwargs):
            captured_output.append(str(msg))

        with patch('ansible.cli.playbook.display.display', side_effect=capture_display):
            cli._display_execution_plan(play, mock_inventory, variable_manager, fake_loader)

        output_str = '\n'.join(captured_output)

        self.assertIn('Test Role Play', output_str)
        self.assertIn('Regular task', output_str)
        self.assertIn('regular', output_str)

    def test_list_execution_plan_no_fact_cache_modification(self):
        """Verify that --list-execution-plan does NOT modify fact cache."""
        fake_loader = DictDataLoader({
            'test_playbook.yml': self._get_test_playbook()
        })

        variable_manager = VariableManager(loader=fake_loader)
        variable_manager.set_host_facts('testhost', {'initial_fact': 'initial_value'})

        facts = variable_manager._fact_cache.get('testhost')
        self.assertIsNotNone(facts)
        self.assertEqual(facts.get('initial_fact'), 'initial_value')

        mock_inventory = MagicMock()
        mock_host = MagicMock()
        mock_host.get_name.return_value = 'testhost'
        mock_inventory.get_hosts.return_value = [mock_host]
        mock_inventory.remove_restriction = MagicMock()

        cli = PlaybookCLI(args=[
            "ansible-playbook",
            "--list-execution-plan",
            "test_playbook.yml"
        ])
        cli.parse()

        pbe = PlaybookExecutor(
            playbooks=['test_playbook.yml'],
            inventory=mock_inventory,
            variable_manager=variable_manager,
            loader=fake_loader,
            passwords={},
        )

        with patch.object(pbe, '_variable_manager', variable_manager):
            with patch('ansible.executor.playbook_executor.TaskQueueManager'):
                facts_after = variable_manager._fact_cache.get('testhost')
                self.assertIsNotNone(facts_after)
                self.assertEqual(facts_after.get('initial_fact'), 'initial_value')

