"""Compatibility façade; workflow rules live in independent modules."""
from .models import Workflow
from .workflows import pole, fdt, fat_line, before_splitter, after_splitter, opm, punchlist


def plan_code_workflow(photos, spec, workflow):
    return fat_line.plan(photos, spec) if workflow == Workflow.FAT_LINE else fdt.plan(photos, spec)


def plan_before_splitter(photos, spec):
    return before_splitter.plan(photos, spec)


def plan_after_splitter(photos, spec):
    return after_splitter.plan(photos, spec)


def plan_opm_fat(photos, spec):
    return opm.plan(photos, spec)


def plan_pole(photos, spec):
    return pole.plan(photos, spec)


def plan_punchlist(photos, spec):
    return punchlist.plan(photos, spec)
