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

import dataclasses
import typing as t

from ansible import constants as C
from ansible.playbook.play import Play
from ansible.playbook.block import Block
from ansible.playbook.task import Task

if t.TYPE_CHECKING:
    from ansible.inventory.host import Host


__all__ = [
    'PlanTask',
    'PlanBlock',
    'PlayPlan',
    'RuntimeBoundaryType',
    'generate_play_plan',
]


class RuntimeBoundaryType:
    CONDITIONAL = 'conditional'
    LOOP = 'loop'
    DYNAMIC_INCLUDE = 'dynamic_include'


@dataclasses.dataclass
class PlanTask:
    task: Task
    skip_reason: str | None = None
    is_runtime_boundary: bool = False
    runtime_type: str | None = None

    def __post_init__(self):
        if self.is_runtime_boundary and self.runtime_type is None:
            raise ValueError("runtime_type must be set when is_runtime_boundary is True")


@dataclasses.dataclass
class PlanBlock:
    block: Block
    tasks: list[PlanTask] = dataclasses.field(default_factory=list)
    rescue: list[PlanTask] = dataclasses.field(default_factory=list)
    always: list[PlanTask] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class PlayPlan:
    play: Play
    blocks: list[PlanBlock] = dataclasses.field(default_factory=list)
    matched_hosts: list[Host] = dataclasses.field(default_factory=list)
    all_hosts: list[Host] = dataclasses.field(default_factory=list)


def _determine_skip_reason(task: Task, only_tags: set[str], skip_tags: set[str], all_vars: dict) -> str | None:
    if task.evaluate_tags(only_tags, skip_tags, all_vars):
        return None

    tags = set(task.tags) if task.tags else task.untagged

    if only_tags:
        if 'always' in tags:
            pass
        elif ('all' in only_tags and 'never' not in tags):
            pass
        elif not tags.isdisjoint(only_tags):
            pass
        elif 'tagged' in only_tags and tags != task.untagged and 'never' not in tags:
            pass
        else:
            return "tagged task(s) not included in --tags"

    if skip_tags:
        if 'all' in skip_tags:
            if 'always' not in tags or 'always' in skip_tags:
                return "tagged task(s) excluded by --skip-tags"
        elif not tags.isdisjoint(skip_tags):
            return "tagged task(s) excluded by --skip-tags"
        elif 'tagged' in skip_tags and tags != task.untagged:
            return "tagged task(s) excluded by --skip-tags"

    return "tagged task(s) not included"


def _check_runtime_boundary(task: Task) -> tuple[bool, str | None]:
    if task.action in C._ACTION_ALL_INCLUDES:
        return True, RuntimeBoundaryType.DYNAMIC_INCLUDE

    if task.when:
        return True, RuntimeBoundaryType.CONDITIONAL

    if task.loop is not None:
        return True, RuntimeBoundaryType.LOOP

    return False, None


def _process_task_list(
    task_list: list[Block | Task],
    only_tags: set[str],
    skip_tags: set[str],
    all_vars: dict,
) -> list[PlanTask]:
    plan_tasks: list[PlanTask] = []

    for item in task_list:
        if isinstance(item, Block):
            for task in item.get_tasks():
                plan_tasks.append(_create_plan_task(task, only_tags, skip_tags, all_vars))
        else:
            plan_tasks.append(_create_plan_task(item, only_tags, skip_tags, all_vars))

    return plan_tasks


def _create_plan_task(
    task: Task,
    only_tags: set[str],
    skip_tags: set[str],
    all_vars: dict,
) -> PlanTask:
    skip_reason = _determine_skip_reason(task, only_tags, skip_tags, all_vars)
    is_runtime_boundary, runtime_type = _check_runtime_boundary(task)

    return PlanTask(
        task=task,
        skip_reason=skip_reason,
        is_runtime_boundary=is_runtime_boundary,
        runtime_type=runtime_type,
    )


def generate_play_plan(
    play: Play,
    all_vars: dict,
    all_hosts: list[Host],
    matched_hosts: list[Host],
    only_tags: set[str] | None = None,
    skip_tags: set[str] | None = None,
) -> PlayPlan:
    only_tags = only_tags or set()
    skip_tags = skip_tags or set()

    plan = PlayPlan(
        play=play,
        all_hosts=all_hosts,
        matched_hosts=matched_hosts,
    )

    for block in play.compile():
        plan_block = PlanBlock(block=block)

        plan_block.tasks = _process_task_list(block.block, only_tags, skip_tags, all_vars)
        plan_block.rescue = _process_task_list(block.rescue, only_tags, skip_tags, all_vars)
        plan_block.always = _process_task_list(block.always, only_tags, skip_tags, all_vars)

        plan.blocks.append(plan_block)

    return plan
