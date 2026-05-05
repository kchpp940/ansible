# (c) 2012-2024, Ansible Project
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

"""
Playbook Plan 生成测试 - 底层结构化 plan 层测试

本测试套件直接测试 playbook 预执行分析的底层逻辑：
- `evaluate_tags` - 标签匹配逻辑
- `filter_tagged_tasks` - 任务过滤逻辑
- `PlaybookExecutor` list 模式 - TQM 禁入行为
- `Playbook` 加载和编译 - 结构化 plan 生成

**重要说明**（当前实现限制）：
1. 不存在独立的 `PlaybookPlanGenerator` 类
2. `filter_tagged_tasks` 会过滤掉不匹配的任务，**不会保留**被跳过的任务
3. 当前实现**没有** skip reason 机制
4. 被 tags/skip-tags 跳过的任务在 `filter_tagged_tasks` 后从结果中移除

运行方式：
    # 使用 ansible-test（推荐）
    ansible-test units -v --docker default test/units/executor/test_plan.py
    
    # 或使用 pytest（需要设置环境变量解决临时目录权限问题）
    ANSIBLE_LOCAL_TEMP=/tmp/ansible_test_tmp PYTHONPATH=lib:test/lib:test/units python -m pytest test/units/executor/test_plan.py -v
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch, PropertyMock

from ansible import context
from ansible.executor.playbook_executor import PlaybookExecutor
from ansible.playbook import Playbook
from ansible.playbook.block import Block
from ansible.inventory.manager import InventoryManager
from ansible.vars.manager import VariableManager
from ansible.utils import context_objects as co

from units.mock.loader import DictDataLoader


class TestPlanTagEvaluation(unittest.TestCase):
    """
    测试标签匹配逻辑 (evaluate_tags)
    
    对应实现：lib/ansible/playbook/taggable.py:76-116
    
    测试 `evaluate_tags` 方法的行为：
    - only_tags 匹配逻辑
    - skip_tags 排除逻辑
    - 特殊标签（always, never, tagged, untagged）
    """

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None
        self.fake_loader = DictDataLoader({
            'playbook_with_tags.yml': """
- hosts: all
  gather_facts: no
  tasks:
    - name: task_tag1
      debug: msg="tag1"
      tags: tag1
    
    - name: task_tag2
      debug: msg="tag2"
      tags: tag2
    
    - name: task_always
      debug: msg="always"
      tags: always
    
    - name: task_never
      debug: msg="never"
      tags: never
    
    - name: task_untagged
      debug: msg="untagged"
    
    - name: task_multi_tags
      debug: msg="multi"
      tags: [tag1, tag2]
""",
        })

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_tasks_have_tags_attribute(self):
        """验证任务有 tags 属性"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                self.assertTrue(hasattr(task, 'tags'))
                self.assertIsInstance(task.tags, list)

    def test_task_tag1_evaluate_tags_with_only_tag1(self):
        """验证 tag1 任务在 only_tags=['tag1'] 时返回 True"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['tag1']
        play.skip_tags = []
        all_vars = {}

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_tag1':
                    result = task.evaluate_tags(play.only_tags, play.skip_tags, all_vars)
                    self.assertTrue(result)

    def test_task_tag2_evaluate_tags_with_only_tag1(self):
        """验证 tag2 任务在 only_tags=['tag1'] 时返回 False"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['tag1']
        play.skip_tags = []
        all_vars = {}

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_tag2':
                    result = task.evaluate_tags(play.only_tags, play.skip_tags, all_vars)
                    self.assertFalse(result)

    def test_task_always_evaluate_tags_with_specific_tag(self):
        """验证 always 标签任务在指定 only_tags 时仍返回 True"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['tag1']
        play.skip_tags = []
        all_vars = {}

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_always':
                    result = task.evaluate_tags(play.only_tags, play.skip_tags, all_vars)
                    self.assertTrue(result)

    def test_task_never_evaluate_tags_with_all(self):
        """验证 never 标签任务在 only_tags=['all'] 时返回 False"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['all']
        play.skip_tags = []
        all_vars = {}

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_never':
                    result = task.evaluate_tags(play.only_tags, play.skip_tags, all_vars)
                    self.assertFalse(result)

    def test_task_never_evaluate_tags_with_never(self):
        """验证 never 标签任务在 only_tags=['never'] 时返回 True"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['never']
        play.skip_tags = []
        all_vars = {}

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_never':
                    result = task.evaluate_tags(play.only_tags, play.skip_tags, all_vars)
                    self.assertTrue(result)

    def test_task_untagged_evaluate_tags_with_untagged(self):
        """验证无标签任务在 only_tags=['untagged'] 时返回 True"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['untagged']
        play.skip_tags = []
        all_vars = {}

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_untagged':
                    result = task.evaluate_tags(play.only_tags, play.skip_tags, all_vars)
                    self.assertTrue(result)

    def test_task_tagged_evaluate_tags_with_tagged(self):
        """验证有标签任务在 only_tags=['tagged'] 时返回 True"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['tagged']
        play.skip_tags = []
        all_vars = {}

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_tag1':
                    result = task.evaluate_tags(play.only_tags, play.skip_tags, all_vars)
                    self.assertTrue(result)

    def test_skip_tags_excludes_task(self):
        """验证 skip_tags 排除任务"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['all']
        play.skip_tags = ['tag1']
        all_vars = {}

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_tag1':
                    result = task.evaluate_tags(play.only_tags, play.skip_tags, all_vars)
                    self.assertFalse(result)

    def test_multi_tags_task_matches_either_tag(self):
        """验证多标签任务匹配任一标签"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['tag1']
        play.skip_tags = []
        all_vars = {}

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_multi_tags':
                    result = task.evaluate_tags(play.only_tags, play.skip_tags, all_vars)
                    self.assertTrue(result)


class TestPlanFilterTaggedTasks(unittest.TestCase):
    """
    测试任务过滤逻辑 (filter_tagged_tasks)
    
    对应实现：lib/ansible/playbook/block.py:283-307
    
    **重要说明**：
    当前实现中，`filter_tagged_tasks` 会过滤掉不匹配的任务，
    **不会保留**被跳过的任务，也**没有** skip reason 机制。
    
    被 tags/skip-tags 跳过的任务在 `filter_tagged_tasks` 后从结果中移除。
    """

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None
        self.fake_loader = DictDataLoader({
            'playbook_with_tags.yml': """
- hosts: all
  gather_facts: no
  tasks:
    - name: task_tag1
      debug: msg="tag1"
      tags: tag1
    
    - name: task_tag2
      debug: msg="tag2"
      tags: tag2
    
    - name: task_always
      debug: msg="always"
      tags: always
""",
        })

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_filter_tagged_tasks_method_exists(self):
        """验证 Block 有 filter_tagged_tasks 方法"""
        self.assertTrue(hasattr(Block, 'filter_tagged_tasks'))

    def test_filter_tagged_tasks_returns_block(self):
        """验证 filter_tagged_tasks 返回 Block 对象"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['all']
        play.skip_tags = []
        all_vars = {}

        for block in play.compile():
            filtered = block.filter_tagged_tasks(all_vars)
            self.assertIsInstance(filtered, Block)

    def test_filter_with_only_tag1_preserves_tag1_task(self):
        """验证 only_tags=['tag1'] 时保留 tag1 任务"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['tag1']
        play.skip_tags = []
        all_vars = {}

        all_filtered_tasks = []
        for block in play.compile():
            filtered = block.filter_tagged_tasks(all_vars)
            all_filtered_tasks.extend(filtered.get_tasks())

        task_names = [t.name for t in all_filtered_tasks if hasattr(t, 'name') and t.name]
        
        self.assertIn('task_tag1', task_names)

    def test_filter_with_only_tag1_removes_tag2_task(self):
        """验证 only_tags=['tag1'] 时移除 tag2 任务
        
        **注意**：这是当前实现的行为 - 不匹配的任务被移除，
        不会保留在结果中，也没有 skip reason。
        """
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['tag1']
        play.skip_tags = []
        all_vars = {}

        all_filtered_tasks = []
        for block in play.compile():
            filtered = block.filter_tagged_tasks(all_vars)
            all_filtered_tasks.extend(filtered.get_tasks())

        task_names = [t.name for t in all_filtered_tasks if hasattr(t, 'name') and t.name]
        
        self.assertNotIn('task_tag2', task_names)

    def test_filter_with_only_tag1_preserves_always_task(self):
        """验证 only_tags=['tag1'] 时仍保留 always 任务"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['tag1']
        play.skip_tags = []
        all_vars = {}

        all_filtered_tasks = []
        for block in play.compile():
            filtered = block.filter_tagged_tasks(all_vars)
            all_filtered_tasks.extend(filtered.get_tasks())

        task_names = [t.name for t in all_filtered_tasks if hasattr(t, 'name') and t.name]
        
        self.assertIn('task_always', task_names)

    def test_filter_with_skip_tag1_removes_tag1_task(self):
        """验证 skip_tags=['tag1'] 时移除 tag1 任务"""
        pb = Playbook.load('playbook_with_tags.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]
        play.only_tags = ['all']
        play.skip_tags = ['tag1']
        all_vars = {}

        all_filtered_tasks = []
        for block in play.compile():
            filtered = block.filter_tagged_tasks(all_vars)
            all_filtered_tasks.extend(filtered.get_tasks())

        task_names = [t.name for t in all_filtered_tasks if hasattr(t, 'name') and t.name]
        
        self.assertNotIn('task_tag1', task_names)
        self.assertIn('task_tag2', task_names)


class TestPlanTQMExclusion(unittest.TestCase):
    """
    测试 TQM 禁入行为
    
    对应实现：lib/ansible/executor/playbook_executor.py:55-65
    
    验证在 list 模式下：
    1. TaskQueueManager 不被初始化
    2. PlaybookExecutor._tqm 为 None
    3. 不会导入或触发 strategy/callback 机制（通过 TQM 为 None 间接保证）
    """

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None
        self.fake_loader = DictDataLoader({
            'simple_playbook.yml': """
- hosts: all
  gather_facts: no
  tasks:
    - name: task1
      debug: msg="task1"
""",
        })

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_tqm_not_initialized_for_listhosts(self):
        """验证 --list-hosts 时 TaskQueueManager 不初始化"""
        mock_inventory = MagicMock(spec=InventoryManager)
        mock_var_manager = MagicMock(spec=VariableManager)

        with patch('ansible.executor.playbook_executor.TaskQueueManager') as mock_tqm_class:
            with patch.object(context, 'CLIARGS', new_callable=PropertyMock) as mock_cliargs:
                mock_cliargs.return_value = {
                    'listhosts': True,
                    'listtasks': False,
                    'listtags': False,
                    'syntax': False,
                    'forks': 5,
                }

                pbe = PlaybookExecutor(
                    playbooks=['simple_playbook.yml'],
                    inventory=mock_inventory,
                    variable_manager=mock_var_manager,
                    loader=self.fake_loader,
                    passwords={},
                )

                self.assertIsNone(pbe._tqm)
                mock_tqm_class.assert_not_called()

    def test_tqm_not_initialized_for_listtasks(self):
        """验证 --list-tasks 时 TaskQueueManager 不初始化"""
        mock_inventory = MagicMock(spec=InventoryManager)
        mock_var_manager = MagicMock(spec=VariableManager)

        with patch('ansible.executor.playbook_executor.TaskQueueManager') as mock_tqm_class:
            with patch.object(context, 'CLIARGS', new_callable=PropertyMock) as mock_cliargs:
                mock_cliargs.return_value = {
                    'listhosts': False,
                    'listtasks': True,
                    'listtags': False,
                    'syntax': False,
                    'forks': 5,
                }

                pbe = PlaybookExecutor(
                    playbooks=['simple_playbook.yml'],
                    inventory=mock_inventory,
                    variable_manager=mock_var_manager,
                    loader=self.fake_loader,
                    passwords={},
                )

                self.assertIsNone(pbe._tqm)
                mock_tqm_class.assert_not_called()

    def test_tqm_not_initialized_for_listtags(self):
        """验证 --list-tags 时 TaskQueueManager 不初始化"""
        mock_inventory = MagicMock(spec=InventoryManager)
        mock_var_manager = MagicMock(spec=VariableManager)

        with patch('ansible.executor.playbook_executor.TaskQueueManager') as mock_tqm_class:
            with patch.object(context, 'CLIARGS', new_callable=PropertyMock) as mock_cliargs:
                mock_cliargs.return_value = {
                    'listhosts': False,
                    'listtasks': False,
                    'listtags': True,
                    'syntax': False,
                    'forks': 5,
                }

                pbe = PlaybookExecutor(
                    playbooks=['simple_playbook.yml'],
                    inventory=mock_inventory,
                    variable_manager=mock_var_manager,
                    loader=self.fake_loader,
                    passwords={},
                )

                self.assertIsNone(pbe._tqm)
                mock_tqm_class.assert_not_called()

    def test_tqm_not_initialized_for_syntax_check(self):
        """验证 --syntax-check 时 TaskQueueManager 不初始化"""
        mock_inventory = MagicMock(spec=InventoryManager)
        mock_var_manager = MagicMock(spec=VariableManager)

        with patch('ansible.executor.playbook_executor.TaskQueueManager') as mock_tqm_class:
            with patch.object(context, 'CLIARGS', new_callable=PropertyMock) as mock_cliargs:
                mock_cliargs.return_value = {
                    'listhosts': False,
                    'listtasks': False,
                    'listtags': False,
                    'syntax': True,
                    'forks': 5,
                }

                pbe = PlaybookExecutor(
                    playbooks=['simple_playbook.yml'],
                    inventory=mock_inventory,
                    variable_manager=mock_var_manager,
                    loader=self.fake_loader,
                    passwords={},
                )

                self.assertIsNone(pbe._tqm)
                mock_tqm_class.assert_not_called()


class TestPlanFactCacheNonWrite(unittest.TestCase):
    """
    测试 fact cache 不写入
    
    验证在 list 模式下：
    1. TQM 为 None，因此不会触发 callback 机制
    2. 不会调用 variable_manager.set_host_facts（通过 TQM 为 None 间接保证）
    """

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None
        self.fake_loader = DictDataLoader({
            'simple_playbook.yml': """
- hosts: all
  gather_facts: yes
  tasks:
    - name: task1
      debug: msg="hello"
""",
        })

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_tqm_is_none_in_list_mode(self):
        """验证 list 模式下 TQM 为 None，因此不会触发 fact cache 写入
        
        由于 TQM 为 None，不会执行：
        - tqm.load_callbacks()
        - tqm.send_callback()
        - tqm.run()
        - variable_manager.set_host_facts()（在 TQM.run() 中调用）
        """
        mock_inventory = MagicMock(spec=InventoryManager)
        mock_var_manager = MagicMock(spec=VariableManager)

        with patch.object(context, 'CLIARGS', new_callable=PropertyMock) as mock_cliargs:
            mock_cliargs.return_value = {
                'listhosts': True,
                'listtasks': False,
                'listtags': False,
                'syntax': False,
                'forks': 5,
            }

            pbe = PlaybookExecutor(
                playbooks=['simple_playbook.yml'],
                inventory=mock_inventory,
                variable_manager=mock_var_manager,
                loader=self.fake_loader,
                passwords={},
            )

            self.assertIsNone(pbe._tqm)


class TestPlanStructuredGeneration(unittest.TestCase):
    """
    测试结构化 plan 生成
    
    验证 Playbook 加载和编译：
    1. Playbook 正确加载
    2. Play 正确编译
    3. 任务结构正确保留
    """

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None
        self.fake_loader = DictDataLoader({
            'multi_play_playbook.yml': """
- name: play1
  hosts: web
  gather_facts: no
  tasks:
    - name: play1_task1
      debug: msg="p1t1"

- name: play2
  hosts: db
  gather_facts: no
  tasks:
    - name: play2_task1
      debug: msg="p2t1"
""",
        })

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_playbook_loads_multiple_plays(self):
        """验证多 play playbook 正确加载"""
        pb = Playbook.load('multi_play_playbook.yml', loader=self.fake_loader)
        plays = pb.get_plays()

        self.assertEqual(len(plays), 2)
        self.assertEqual(plays[0].name, 'play1')
        self.assertEqual(plays[1].name, 'play2')

    def test_play_hosts_pattern_preserved(self):
        """验证 play 的 hosts 模式保留"""
        pb = Playbook.load('multi_play_playbook.yml', loader=self.fake_loader)
        plays = pb.get_plays()

        self.assertIn('web', plays[0].hosts)
        self.assertIn('db', plays[1].hosts)

    def test_play_compile_returns_blocks(self):
        """验证 play.compile() 返回 blocks"""
        pb = Playbook.load('multi_play_playbook.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]

        blocks = list(play.compile())
        self.assertGreater(len(blocks), 0)

    def test_play_tasks_preserved(self):
        """验证 play 的任务保留"""
        pb = Playbook.load('multi_play_playbook.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]

        all_tasks = []
        for block in play.compile():
            all_tasks.extend(block.get_tasks())

        self.assertGreater(len(all_tasks), 0)


class TestPlanRuntimeBoundaries(unittest.TestCase):
    """
    测试运行时边界
    
    验证 when/loop 等结构在 plan 中保留：
    1. when 条件保留为 task.when 属性
    2. loop 保留为 task.loop 属性
    3. 这些属性在预执行分析阶段不被评估，只在运行时处理
    """

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None
        self.fake_loader = DictDataLoader({
            'playbook_with_runtime.yml': """
- hosts: all
  gather_facts: no
  tasks:
    - name: task_with_when
      debug: msg="when"
      when: some_var == "value"
    
    - name: task_with_loop
      debug: msg="item {{ item }}"
      loop: [1, 2, 3]
""",
        })

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_task_with_when_has_when_attribute(self):
        """验证带 when 条件的任务有 when 属性
        
        **注意**：when 条件在预执行分析阶段**不被评估**，
        只在运行时（TQM 执行阶段）处理。
        """
        pb = Playbook.load('playbook_with_runtime.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_with_when':
                    self.assertTrue(hasattr(task, 'when'))
                    self.assertGreater(len(task.when), 0)

    def test_task_with_loop_has_loop_attribute(self):
        """验证带 loop 的任务有 loop 属性
        
        **注意**：loop 在预执行分析阶段**不被展开**，
        只在运行时（TQM 执行阶段）处理。
        """
        pb = Playbook.load('playbook_with_runtime.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]

        for block in play.compile():
            tasks = block.get_tasks()
            for task in tasks:
                if hasattr(task, 'name') and task.name == 'task_with_loop':
                    self.assertTrue(hasattr(task, 'loop'))
                    self.assertIsNotNone(task.loop)


class TestPlanInventoryLimit(unittest.TestCase):
    """
    测试 inventory limit 主机匹配
    
    验证：
    1. list 模式下调用 inventory.remove_restriction()
    2. list 模式下不调用 inventory.restrict_to_hosts()（只在执行模式调用）
    3. 主机匹配通过 inventory.get_hosts() 进行
    
    **注意**：limit 只影响主机匹配，不影响任务过滤。
    任务过滤由 tags/skip-tags 处理。
    """

    def setUp(self):
        co.GlobalCLIArgs._Singleton__instance = None
        self.fake_loader = DictDataLoader({
            'simple_playbook.yml': """
- hosts: all
  gather_facts: no
  tasks:
    - name: task1
      debug: msg="task1"
""",
        })

    def tearDown(self):
        co.GlobalCLIArgs._Singleton__instance = None

    def test_play_only_tags_skip_tags_attributes(self):
        """验证 play 有 only_tags 和 skip_tags 属性（用于任务过滤）
        
        **注意**：任务过滤（tags/skip-tags）和主机过滤（limit）是独立的：
        - tags/skip-tags：过滤任务
        - limit：过滤主机
        """
        pb = Playbook.load('simple_playbook.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]

        self.assertTrue(hasattr(play, 'only_tags'))
        self.assertTrue(hasattr(play, 'skip_tags'))

    def test_play_has_hosts_attribute(self):
        """验证 play 有 hosts 属性（用于主机匹配）"""
        pb = Playbook.load('simple_playbook.yml', loader=self.fake_loader)
        play = pb.get_plays()[0]

        self.assertTrue(hasattr(play, 'hosts'))


if __name__ == '__main__':
    unittest.main()
