#!/usr/bin/env python
# (c) 2012, Michael DeHaan <michael.dehaan@gmail.com>
# Copyright: (c) 2018, Ansible Project
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# PYTHON_ARGCOMPLETE_OK

from __future__ import annotations

# ansible.cli needs to be imported first, to ensure the source bin/* scripts run that code first
from ansible.cli import CLI

import os
import stat

from ansible import constants as C
from ansible import context
from ansible.cli.arguments import option_helpers as opt_help
from ansible.errors import AnsibleError
from ansible.executor.playbook_executor import PlaybookExecutor
from ansible.module_utils.common.text.converters import to_bytes
from ansible.playbook.block import Block
from ansible.plugins.loader import add_all_plugin_dirs
from ansible.utils.collection_loader import AnsibleCollectionConfig
from ansible.utils.collection_loader._collection_finder import _get_collection_name_from_path, _get_collection_playbook_path
from ansible.utils.display import Display


display = Display()


class PlaybookCLI(CLI):
    """ the tool to run *Ansible playbooks*, which are a configuration and multinode deployment system.
        See the project home page (https://docs.ansible.com) for more information. """

    name = 'ansible-playbook'

    USES_CONNECTION = True

    def init_parser(self):

        # create parser for CLI options
        super(PlaybookCLI, self).init_parser(
            desc="Runs Ansible playbooks, executing the defined tasks on the targeted hosts.")

        opt_help.add_connect_options(self.parser)
        opt_help.add_meta_options(self.parser)
        opt_help.add_runas_options(self.parser)
        opt_help.add_subset_options(self.parser)
        opt_help.add_check_options(self.parser)
        opt_help.add_inventory_options(self.parser)
        opt_help.add_runtask_options(self.parser)
        opt_help.add_vault_options(self.parser)
        opt_help.add_fork_options(self.parser)
        opt_help.add_module_options(self.parser)

        # ansible playbook specific opts
        self.parser.add_argument('--syntax-check', dest='syntax', action='store_true',
                                 help="perform a syntax check on the playbook, but do not execute it")
        self.parser.add_argument('--list-tasks', dest='listtasks', action='store_true',
                                 help="list all tasks that would be executed")
        self.parser.add_argument('--list-tags', dest='listtags', action='store_true',
                                 help="list all available tags")
        self.parser.add_argument('--list-execution-plan', dest='list_execution_plan', action='store_true',
                                 help="display detailed execution plan with play, role, task, tags, when conditions, target hosts and skip reasons")
        self.parser.add_argument('--step', dest='step', action='store_true',
                                 help="one-step-at-a-time: confirm each task before running")
        self.parser.add_argument('--start-at-task', dest='start_at_task',
                                 help="start the playbook at the task matching this name")
        self.parser.add_argument('args', help='Playbook(s)', metavar='playbook', nargs='+')

    def post_process_args(self, options):

        # for listing, we need to know if user had tag input
        # capture here as parent function sets defaults for tags
        havetags = bool(options.tags or options.skip_tags)

        options = super(PlaybookCLI, self).post_process_args(options)

        if options.listtags:
            # default to all tags (including never), when listing tags
            # unless user specified tags
            if not havetags:
                options.tags = ['never', 'all']

        display.verbosity = options.verbosity
        self.validate_conflicts(options, runas_opts=True, fork_opts=True)

        return options

    def _display_execution_plan(self, play, inventory, variable_manager, loader):
        """Display detailed execution plan with play, role, task, tags, when conditions, target hosts and skip reasons."""

        try:
            host_list = ','.join(play.hosts)
        except TypeError:
            host_list = ''

        playhosts = set(inventory.get_hosts(play.hosts))
        check_mode = context.CLIARGS.get('check', False)

        display.display("")
        display.display("=" * 80)
        display.display("EXECUTION PLAN")
        display.display("=" * 80)
        display.display("")
        display.display("Play: %s" % (play.name or host_list))
        display.display("  Host pattern: %s" % play.hosts)
        display.display("  Target hosts (%d): %s" % (len(playhosts), ', '.join(str(h) for h in playhosts)))
        display.display("  Play tags: [%s]" % ', '.join(play.tags))
        if check_mode:
            display.display("  Check mode: enabled")
        display.display("")

        all_vars = variable_manager.get_vars(play=play)

        task_counter = 0
        skipped_by_tags = 0
        tasks_with_when = 0

        def _analyze_skip_reasons(task, all_vars):
            """Analyze potential skip reasons for a task."""
            reasons = []

            only_tags = set(context.CLIARGS.get('tags', [])) or frozenset(('all',))
            skip_tags = set(context.CLIARGS.get('skip_tags', []))

            task_tags = set(task.tags)
            if 'always' in task_tags:
                pass
            elif 'never' in task_tags and 'never' not in only_tags:
                reasons.append("tag 'never' is set and not explicitly requested")
            else:
                if only_tags != frozenset(('all',)):
                    if not (task_tags & only_tags) and 'always' not in task_tags:
                        reasons.append("tags do not match --tags filter")
                if skip_tags:
                    if task_tags & skip_tags:
                        reasons.append("tags match --skip-tags filter")

            if task.when:
                reasons.append("has 'when' condition (evaluation requires runtime context)")

            return reasons

        def _process_block_for_plan(b, indent=0):
            nonlocal task_counter, skipped_by_tags, tasks_with_when
            result = []

            for task in b.block:
                if isinstance(task, Block):
                    result.extend(_process_block_for_plan(task, indent + 2))
                else:
                    if task.action in C._ACTION_META and task.implicit:
                        continue

                    task_counter += 1
                    skip_reasons = _analyze_skip_reasons(task, all_vars)

                    if skip_reasons and any("tags" in r for r in skip_reasons):
                        skipped_by_tags += 1
                    if task.when:
                        tasks_with_when += 1

                    role_name = None
                    if task._role:
                        role_name = task._role.get_name()

                    task_info = {
                        'number': task_counter,
                        'name': task.get_name() if task.name else task.action,
                        'action': task.action,
                        'role': role_name,
                        'tags': list(task.tags),
                        'when': task.when,
                        'skip_reasons': skip_reasons,
                        'indent': indent,
                    }
                    result.append(task_info)

            return result

        all_tasks = []
        for block in play.compile():
            all_tasks.extend(_process_block_for_plan(block))

        if not all_tasks:
            display.display("  No tasks to execute.")
            display.display("")
            return

        display.display("  Tasks (%d total):" % task_counter)
        display.display("")

        for task_info in all_tasks:
            indent_str = " " * (4 + task_info['indent'])
            status_str = "[OK]" if not task_info['skip_reasons'] else "[SKIP]"

            display.display("%s%s Task %d: %s" % (indent_str, status_str, task_info['number'], task_info['name']))

            if task_info['role']:
                display.display("%s         Role: %s" % (indent_str, task_info['role']))

            display.display("%s       Action: %s" % (indent_str, task_info['action']))

            if task_info['tags']:
                display.display("%s         Tags: [%s]" % (indent_str, ', '.join(task_info['tags'])))

            if task_info['when']:
                when_str = ' '.join(str(w) for w in task_info['when'])
                display.display("%s         When: %s" % (indent_str, when_str))

            if task_info['skip_reasons']:
                display.display("%s Skip reasons:" % indent_str)
                for reason in task_info['skip_reasons']:
                    display.display("%s   - %s" % (indent_str, reason))

            display.display("")

        display.display("-" * 80)
        display.display("SUMMARY")
        display.display("-" * 80)
        display.display("")
        display.display("  Total tasks: %d" % task_counter)
        display.display("  Tasks likely skipped by tags: %d" % skipped_by_tags)
        display.display("  Tasks with conditional 'when': %d" % tasks_with_when)
        display.display("  Target hosts: %d" % len(playhosts))
        if check_mode:
            display.display("  Check mode: enabled (no changes will be made)")
        display.display("")
        display.display("=" * 80)
        display.display("")

    def run(self):

        super(PlaybookCLI, self).run()

        # Note: slightly wrong, this is written so that implicit localhost
        # manages passwords
        sshpass = None
        becomepass = None
        passwords = {}

        # initial error check, to make sure all specified playbooks are accessible
        # before we start running anything through the playbook executor
        # also prep plugin paths
        b_playbook_dirs = []
        for playbook in context.CLIARGS['args']:

            # resolve if it is collection playbook with FQCN notation, if not, leaves unchanged
            resource = _get_collection_playbook_path(playbook)
            if resource is not None:
                playbook_collection = resource[2]
            else:
                # not an FQCN so must be a file
                if not os.path.exists(playbook):
                    raise AnsibleError("the playbook: %s could not be found" % playbook)
                if not (os.path.isfile(playbook) or stat.S_ISFIFO(os.stat(playbook).st_mode)):
                    raise AnsibleError("the playbook: %s does not appear to be a file" % playbook)

                # check if playbook is from collection (path can be passed directly)
                playbook_collection = _get_collection_name_from_path(playbook)

            # don't add collection playbooks to adjacency search path
            if not playbook_collection:
                # setup dirs to enable loading plugins from all playbooks in case they add callbacks/inventory/etc
                b_playbook_dir = os.path.dirname(os.path.abspath(to_bytes(playbook, errors='surrogate_or_strict')))
                add_all_plugin_dirs(b_playbook_dir)
                b_playbook_dirs.append(b_playbook_dir)

        if b_playbook_dirs:
            # allow collections adjacent to these playbooks
            # we use list copy to avoid opening up 'adjacency' in the previous loop
            AnsibleCollectionConfig.playbook_paths = b_playbook_dirs

        # don't deal with privilege escalation or passwords when we don't need to
        if not (context.CLIARGS['listhosts'] or context.CLIARGS['listtasks'] or
                context.CLIARGS['listtags'] or context.CLIARGS['syntax'] or
                context.CLIARGS['list_execution_plan']):
            (sshpass, becomepass) = self.ask_passwords()
            passwords = {'conn_pass': sshpass, 'become_pass': becomepass}

        # create base objects
        loader, inventory, variable_manager = self._play_prereqs()

        # (which is not returned in list_hosts()) is taken into account for
        # warning if inventory is empty.  But it can't be taken into account for
        # checking if limit doesn't match any hosts.  Instead we don't worry about
        # limit if only implicit localhost was in inventory to start with.
        #
        # Fix this when we rewrite inventory by making localhost a real host (and thus show up in list_hosts())
        CLI.get_host_list(inventory, context.CLIARGS['subset'])

        # create the playbook executor, which manages running the plays via a task queue manager
        pbex = PlaybookExecutor(playbooks=context.CLIARGS['args'], inventory=inventory,
                                variable_manager=variable_manager, loader=loader,
                                passwords=passwords)

        results = pbex.run()

        if isinstance(results, list):
            for p in results:

                display.display('\nplaybook: %s' % p['playbook'])
                for idx, play in enumerate(p['plays']):
                    if play._included_path is not None:
                        loader.set_basedir(play._included_path)
                    else:
                        pb_dir = os.path.realpath(os.path.dirname(p['playbook']))
                        loader.set_basedir(pb_dir)

                    # show host list if we were able to template into a list
                    try:
                        host_list = ','.join(play.hosts)
                    except TypeError:
                        host_list = ''

                    msg = "\n  play #%d (%s): %s" % (idx + 1, host_list, play.name)
                    mytags = set(play.tags)
                    msg += '\tTAGS: [%s]' % (','.join(mytags))

                    if context.CLIARGS['listhosts']:
                        playhosts = set(inventory.get_hosts(play.hosts))
                        msg += "\n    pattern: %s\n    hosts (%d):" % (play.hosts, len(playhosts))
                        for host in playhosts:
                            msg += "\n      %s" % host

                    display.display(msg)

                    all_tags = set()
                    if context.CLIARGS['listtags'] or context.CLIARGS['listtasks']:
                        taskmsg = ''
                        if context.CLIARGS['listtasks']:
                            taskmsg = '    tasks:\n'

                        def _process_block(b):
                            taskmsg = ''
                            for task in b.block:
                                if isinstance(task, Block):
                                    taskmsg += _process_block(task)
                                else:
                                    if task.action in C._ACTION_META and task.implicit:
                                        continue

                                    all_tags.update(task.tags)
                                    if context.CLIARGS['listtasks']:
                                        cur_tags = list(mytags.union(set(task.tags)))
                                        cur_tags.sort()
                                        if task.name:
                                            taskmsg += "      %s" % task.get_name()
                                        else:
                                            taskmsg += "      %s" % task.action
                                        taskmsg += "\tTAGS: [%s]\n" % ', '.join(cur_tags)

                            return taskmsg

                        all_vars = variable_manager.get_vars(play=play)
                        for block in play.compile():
                            block = block.filter_tagged_tasks(all_vars)
                            if not block.has_tasks():
                                continue
                            taskmsg += _process_block(block)

                        if context.CLIARGS['listtags']:
                            cur_tags = list(mytags.union(all_tags))
                            cur_tags.sort()
                            taskmsg += "      TASK TAGS: [%s]\n" % ', '.join(cur_tags)

                        display.display(taskmsg)

                    if context.CLIARGS['list_execution_plan']:
                        self._display_execution_plan(play, inventory, variable_manager, loader)

            return 0
        else:
            return results


def main(args=None):
    PlaybookCLI.cli_executor(args)


if __name__ == '__main__':
    main()
