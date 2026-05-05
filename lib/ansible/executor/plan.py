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

import typing as t

from dataclasses import dataclass, field
from enum import Enum

from ansible import constants as C
from ansible.playbook import Playbook
from ansible.playbook.block import Block
from ansible.playbook.task_include import TaskInclude
from ansible.playbook.role_include import IncludeRole
from ansible.utils.collection_loader import AnsibleCollectionConfig
from ansible.utils.collection_loader._collection_finder import _get_collection_name_from_path, _get_collection_playbook_path
from ansible.utils.display import Display


display = Display()


class RuntimeBoundaryType(Enum):
    WHEN = 'when'
    LOOP = 'loop'
    INCLUDE_DYNAMIC = 'include_dynamic'
    TEMPLATED_TAGS = 'templated_tags'
    TEMPLATED_ACTION = 'templated_action'


class SkipReasonType(Enum):
    TAGS_NOT_MATCHED = 'tags_not_matched'
    SKIP_TAGS_MATCHED = 'skip_tags_matched'
    IMPLICIT_META = 'implicit_meta'


@dataclass
class RuntimeBoundary:
    boundary_type: RuntimeBoundaryType
    description: str = ''

    def __repr__(self):
        return f"RuntimeBoundary({self.boundary_type.value})"


@dataclass
class TaskPlan:
    task: t.Any
    name: str
    action: str
    tags: list[str]
    resolved_tags: set[str]
    runtime_boundaries: list[RuntimeBoundary] = field(default_factory=list)
    is_include: bool = False
    is_static_include: bool = False
    is_role_task: bool = False
    role_name: str | None = None
    skipped: bool = False
    skip_reason: SkipReasonType | None = None
    skip_reason_details: str | None = None

    @property
    def has_runtime_dependency(self) -> bool:
        return len(self.runtime_boundaries) > 0

    @classmethod
    def from_task(
        cls,
        task: t.Any,
        all_vars: dict,
        only_tags: set[str],
        skip_tags: set[str],
        skipped: bool = False,
        skip_reason: SkipReasonType | None = None,
        skip_reason_details: str | None = None,
    ) -> 'TaskPlan':
        from ansible._internal._templating._jinja_bits import is_possibly_template
        from ansible.playbook.task import Task

        runtime_boundaries: list[RuntimeBoundary] = []

        if getattr(task, 'when', None):
            for cond in task.when:
                if is_possibly_template(cond):
                    runtime_boundaries.append(RuntimeBoundary(
                        RuntimeBoundaryType.WHEN,
                        f"Task has conditional: {cond}"
                    ))
                    break

        if getattr(task, 'loop', None) is not None:
            runtime_boundaries.append(RuntimeBoundary(
                RuntimeBoundaryType.LOOP,
                "Task has loop"
            ))

        if task.tags:
            for tag in task.tags:
                if isinstance(tag, str) and is_possibly_template(tag):
                    runtime_boundaries.append(RuntimeBoundary(
                        RuntimeBoundaryType.TEMPLATED_TAGS,
                        f"Task has templated tag: {tag}"
                    ))
                    break

        if is_possibly_template(task.action):
            runtime_boundaries.append(RuntimeBoundary(
                RuntimeBoundaryType.TEMPLATED_ACTION,
                f"Task has templated action: {task.action}"
            ))

        is_include = False
        is_static_include = False

        if isinstance(task, TaskInclude):
            is_include = True
            is_static_include = task.statically_loaded
            if not is_static_include:
                runtime_boundaries.append(RuntimeBoundary(
                    RuntimeBoundaryType.INCLUDE_DYNAMIC,
                    f"Dynamic include: {task.action}"
                ))
        elif isinstance(task, IncludeRole):
            is_include = True
            is_static_include = getattr(task, 'statically_loaded', False)
            if not is_static_include:
                runtime_boundaries.append(RuntimeBoundary(
                    RuntimeBoundaryType.INCLUDE_DYNAMIC,
                    f"Dynamic include_role"
                ))

        role_name = None
        is_role_task = False
        if task._role is not None:
            is_role_task = True
            role_name = task._role.get_name()

        resolved_tags = set()
        if task.tags:
            resolved_tags = set(task.tags)

        return cls(
            task=task,
            name=task.get_name() if task.name else task.action,
            action=task.action,
            tags=list(task.tags) if task.tags else [],
            resolved_tags=resolved_tags,
            runtime_boundaries=runtime_boundaries,
            is_include=is_include,
            is_static_include=is_static_include,
            is_role_task=is_role_task,
            role_name=role_name,
            skipped=skipped,
            skip_reason=skip_reason,
            skip_reason_details=skip_reason_details,
        )

    def get_display_name(self) -> str:
        return self.name

    def get_display_tags(self) -> list[str]:
        return sorted(self.resolved_tags)


@dataclass
class BlockPlan:
    block: Block | None
    task_plans: list[TaskPlan] = field(default_factory=list)
    rescue_plans: list[TaskPlan] = field(default_factory=list)
    always_plans: list[TaskPlan] = field(default_factory=list)

    def has_tasks(self) -> bool:
        return len(self.task_plans) > 0 or len(self.rescue_plans) > 0 or len(self.always_plans) > 0

    def all_task_plans(self) -> t.Generator[TaskPlan, None, None]:
        yield from self.task_plans
        yield from self.rescue_plans
        yield from self.always_plans


@dataclass
class PlayPlan:
    play: t.Any
    name: str
    hosts_pattern: str
    matched_hosts: list[t.Any]
    block_plans: list[BlockPlan] = field(default_factory=list)
    play_tags: set[str] = field(default_factory=set)
    all_available_tags: set[str] = field(default_factory=set)

    @property
    def host_count(self) -> int:
        return len(self.matched_hosts)

    def all_task_plans(self) -> t.Generator[TaskPlan, None, None]:
        for block_plan in self.block_plans:
            yield from block_plan.all_task_plans()

    def collect_all_tags(self) -> set[str]:
        all_tags = set(self.play_tags)
        for task_plan in self.all_task_plans():
            all_tags.update(task_plan.resolved_tags)
        self.all_available_tags = all_tags
        return all_tags


@dataclass
class PlaybookPlan:
    playbook_path: str
    play_plans: list[PlayPlan] = field(default_factory=list)

    @property
    def play_count(self) -> int:
        return len(self.play_plans)

    def all_play_plans(self) -> t.Generator[PlayPlan, None, None]:
        yield from self.play_plans


class PlaybookPlanGenerator:
    def __init__(
        self,
        inventory: t.Any,
        variable_manager: t.Any,
        loader: t.Any,
        only_tags: set[str] | None = None,
        skip_tags: set[str] | None = None,
        subset_pattern: str | None = None,
    ):
        self._inventory = inventory
        self._variable_manager = variable_manager
        self._loader = loader
        self._only_tags = only_tags if only_tags is not None else {'all'}
        self._skip_tags = skip_tags if skip_tags is not None else set()
        self._subset_pattern = subset_pattern

    def generate(self, playbook_paths: list[str]) -> list[PlaybookPlan]:
        plans = []
        for playbook_path in playbook_paths:
            plan = self._generate_single_playbook(playbook_path)
            if plan is not None:
                plans.append(plan)
        return plans

    def _generate_single_playbook(self, playbook_path: str) -> PlaybookPlan | None:
        resource = _get_collection_playbook_path(playbook_path)
        if resource is not None:
            actual_path = resource[1]
            playbook_collection = resource[2]
        else:
            actual_path = playbook_path
            playbook_collection = _get_collection_name_from_path(playbook_path)

        if playbook_collection:
            display.v("generating plan for playbook inside collection {0}".format(playbook_collection))
            AnsibleCollectionConfig.default_collection = playbook_collection
        else:
            AnsibleCollectionConfig.default_collection = None

        try:
            pb = Playbook.load(
                actual_path,
                variable_manager=self._variable_manager,
                loader=self._loader
            )
        except Exception as e:
            display.error(f"Failed to load playbook {playbook_path}: {e}")
            return None

        playbook_plan = PlaybookPlan(playbook_path=playbook_path)

        for play in pb.get_plays():
            if play._included_path is not None:
                self._loader.set_basedir(play._included_path)
            else:
                self._loader.set_basedir(pb._basedir)

            play_plan = self._generate_play_plan(play, pb)
            if play_plan is not None:
                playbook_plan.play_plans.append(play_plan)

        return playbook_plan

    def _generate_play_plan(self, play: t.Any, pb: t.Any) -> PlayPlan | None:
        try:
            hosts_pattern = self._get_hosts_pattern(play)
        except TypeError:
            hosts_pattern = ''

        matched_hosts = self._get_matched_hosts(play)
        play_tags = set(play.tags)

        play_plan = PlayPlan(
            play=play,
            name=play.get_name(),
            hosts_pattern=hosts_pattern,
            matched_hosts=matched_hosts,
            play_tags=play_tags,
        )

        all_vars = self._variable_manager.get_vars(play=play)

        for block in play.compile():
            block_plan = self._generate_block_plan(block, all_vars, play)
            if block_plan.has_tasks():
                play_plan.block_plans.append(block_plan)

        play_plan.collect_all_tags()

        return play_plan

    def _get_hosts_pattern(self, play: t.Any) -> str:
        try:
            return ','.join(play.hosts)
        except TypeError:
            return str(play.hosts) if play.hosts else ''

    def _get_matched_hosts(self, play: t.Any) -> list[t.Any]:
        self._inventory.remove_restriction()

        if self._subset_pattern:
            self._inventory.subset(self._subset_pattern)

        try:
            hosts = list(self._inventory.get_hosts(play.hosts))
        except Exception:
            hosts = []

        return hosts

    def _generate_block_plan(
        self,
        block: Block,
        all_vars: dict,
        play: t.Any,
    ) -> BlockPlan:
        block_plan = BlockPlan(block=block)

        block_plan.task_plans = self._process_task_list(
            block.block,
            all_vars,
            play,
        )
        block_plan.rescue_plans = self._process_task_list(
            block.rescue,
            all_vars,
            play,
        )
        block_plan.always_plans = self._process_task_list(
            block.always,
            all_vars,
            play,
        )

        return block_plan

    def _process_task_list(
        self,
        task_list: list,
        all_vars: dict,
        play: t.Any,
    ) -> list[TaskPlan]:
        plans: list[TaskPlan] = []

        for item in task_list:
            if isinstance(item, Block):
                nested_block_plan = self._generate_block_plan(item, all_vars, play)
                plans.extend(nested_block_plan.task_plans)
                plans.extend(nested_block_plan.rescue_plans)
                plans.extend(nested_block_plan.always_plans)
            else:
                skipped = False
                skip_reason = None
                skip_reason_details = None

                if item.action in C._ACTION_META and item.implicit:
                    skipped = True
                    skip_reason = SkipReasonType.IMPLICIT_META
                    skip_reason_details = "Implicit meta task"
                else:
                    tags_match = item.evaluate_tags(self._only_tags, self._skip_tags, all_vars=all_vars)
                    if not tags_match:
                        skipped = True
                        item_tags = set(item.tags) if item.tags else frozenset(['untagged'])

                        if self._skip_tags and not item_tags.isdisjoint(self._skip_tags):
                            skip_reason = SkipReasonType.SKIP_TAGS_MATCHED
                            skip_reason_details = f"Task tags match skip_tags: {self._skip_tags}"
                        elif self._only_tags and item_tags.isdisjoint(self._only_tags):
                            skip_reason = SkipReasonType.TAGS_NOT_MATCHED
                            skip_reason_details = f"Task tags do not match only_tags: {self._only_tags}"
                        else:
                            skip_reason = SkipReasonType.TAGS_NOT_MATCHED
                            skip_reason_details = "Task excluded by tag filter"

                task_plan = TaskPlan.from_task(
                    item,
                    all_vars,
                    self._only_tags,
                    self._skip_tags,
                    skipped=skipped,
                    skip_reason=skip_reason,
                    skip_reason_details=skip_reason_details,
                )
                plans.append(task_plan)

        return plans


class PlaybookPlanRenderer:
    """
    Renders PlaybookPlan structures into the same output format
    as the original ansible-playbook CLI display logic.
    """

    def __init__(self, display: t.Any | None = None):
        self._display = display or Display()

    def render_list(
        self,
        plans: list[PlaybookPlan],
        list_hosts: bool = False,
        list_tasks: bool = False,
        list_tags: bool = False,
    ) -> None:
        """
        Render the plans in the same format as the original CLI list output.
        """
        for playbook_plan in plans:
            self._display.display('\nplaybook: %s' % playbook_plan.playbook_path)

            for idx, play_plan in enumerate(playbook_plan.play_plans):
                self._render_play_header(play_plan, idx + 1)

                if list_hosts:
                    self._render_host_list(play_plan)

                self._display.display(self._play_header_msg)

                if list_tasks or list_tags:
                    task_msg = self._render_tasks_and_tags(
                        play_plan,
                        list_tasks=list_tasks,
                        list_tags=list_tags,
                    )
                    self._display.display(task_msg)

    def _render_play_header(self, play_plan: PlayPlan, play_number: int) -> None:
        """Render the play header message."""
        msg = "\n  play #%d (%s): %s" % (
            play_number,
            play_plan.hosts_pattern,
            play_plan.name,
        )
        msg += '\tTAGS: [%s]' % (','.join(play_plan.play_tags))
        self._play_header_msg = msg

    def _render_host_list(self, play_plan: PlayPlan) -> None:
        """Render the host list portion of the output."""
        playhosts = set(play_plan.matched_hosts)
        msg = self._play_header_msg
        msg += "\n    pattern: %s\n    hosts (%d):" % (
            play_plan.play.hosts if hasattr(play_plan.play, 'hosts') else play_plan.hosts_pattern,
            len(playhosts),
        )
        for host in playhosts:
            msg += "\n      %s" % host
        self._play_header_msg = msg

    def _render_tasks_and_tags(
        self,
        play_plan: PlayPlan,
        list_tasks: bool = False,
        list_tags: bool = False,
    ) -> str:
        """
        Render tasks and tags in the same format as the original _process_block logic.
        """
        taskmsg = ''
        if list_tasks:
            taskmsg = '    tasks:\n'

        mytags = play_plan.play_tags
        all_tags = set()

        if hasattr(play_plan.play, 'compile'):
            all_vars = {}
            if hasattr(play_plan.play, '_variable_manager') and play_plan.play._variable_manager:
                all_vars = play_plan.play._variable_manager.get_vars(play=play_plan.play)
            elif hasattr(play_plan, '_all_vars'):
                all_vars = play_plan._all_vars

            def _process_block(b):
                nonlocal taskmsg, all_tags
                inner_msg = ''
                for task in b.block:
                    if isinstance(task, Block):
                        inner_msg += _process_block(task)
                    else:
                        if task.action in C._ACTION_META and task.implicit:
                            continue

                        all_tags.update(task.tags)
                        if list_tasks:
                            cur_tags = list(mytags.union(set(task.tags)))
                            cur_tags.sort()
                            if task.name:
                                inner_msg += "      %s" % task.get_name()
                            else:
                                inner_msg += "      %s" % task.action
                            inner_msg += "\tTAGS: [%s]\n" % ', '.join(cur_tags)

                return inner_msg

            for block in play_plan.play.compile():
                filtered_block = block.filter_tagged_tasks(all_vars) if all_vars else block
                if not filtered_block.has_tasks():
                    continue
                taskmsg += _process_block(filtered_block)
        else:
            for task_plan in play_plan.all_task_plans():
                all_tags.update(task_plan.resolved_tags)
                if list_tasks:
                    cur_tags = list(mytags.union(task_plan.resolved_tags))
                    cur_tags.sort()
                    taskmsg += "      %s" % task_plan.get_display_name()
                    taskmsg += "\tTAGS: [%s]\n" % ', '.join(cur_tags)

        if list_tags:
            cur_tags = list(mytags.union(all_tags))
            cur_tags.sort()
            taskmsg += "      TASK TAGS: [%s]\n" % ', '.join(cur_tags)

        return taskmsg

    def render_to_string(
        self,
        plans: list[PlaybookPlan],
        list_hosts: bool = False,
        list_tasks: bool = False,
        list_tags: bool = False,
    ) -> str:
        """
        Render the plans to a string instead of displaying directly.
        Useful for testing or programmatic use.
        """
        from io import StringIO
        import sys

        original_stdout = sys.stdout
        sys.stdout = StringIO()

        try:
            self.render_list(plans, list_hosts, list_tasks, list_tags)
            return sys.stdout.getvalue()
        finally:
            sys.stdout = original_stdout
