"""The Result files panel on a run's page (core.panels): the files imported onto the run and,
for a role that enters results, the way to import one."""

from catalog.permissions import KEEPER_ROLES
from results.permissions import ENTRY_ROLES

from . import selectors, services


def run_panel(run, roles):
    roles = roles["user_roles"]
    return {
        "result_files": selectors.files_of_run(run),
        "can_import": bool(set(roles).intersection(ENTRY_ROLES)),
        "has_mapping": services.mapping_of(run.test_id) is not None,
        "can_keep_mapping": bool(set(roles).intersection(KEEPER_ROLES)),
    }
