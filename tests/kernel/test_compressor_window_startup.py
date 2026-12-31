#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check added startup code in CI, or audit a fully replayed XNU tree locally."""
from pathlib import Path
import re,sys
def check_sizing(c, debug):
    # The old heap claim must not size the dedicated pool before mode selection.
    assert re.search(r'#if !\(defined\(XNU_VM_GUEST\) && defined\(__arm64__\)\)\s*'
                     r'STARTUP\(KMEM, STARTUP_RANK_FIRST, vm_compressor_set_size\);\s*'
                     r'KMEM_RANGE_REGISTER_DYNAMIC\(compressor,.*?\}\);\s*#endif', c, re.S)
    assert c.count('STARTUP(KMEM, STARTUP_RANK_FIRST, vm_compressor_set_size);') == 1
    assert re.search(r'vm_compressor_out_of_space\(void\)\s*\{\s*'
                     r'if \(!VM_CONFIG_COMPRESSOR_IS_PRESENT\) \{\s*return false;', c)
    assert re.search(r'panic_display_compressor_stats\(void\)\s*\{\s*(?:/\*[^*]*\*/\s*)?'
                     r'if \(!c_segments_limit \|\| !c_segment_pages_compressed_limit\) \{\s*return;', debug)
    cap = 'c_segments_limit = vm_compressor_kva_cap_segments_to_budget(budget - guard_budget,'
    pages = 'c_segment_pages_compressed_limit = vm_compressor_kva_page_limit(c_segments_limit,'
    assert c.index(cap) < c.index(pages)
    assert 'if (!c_segments_limit || (vm_compression_limit && c_segments_limit != requested))' in c

def check_finish(finish):
    assert re.search(r'vm_compressor_finish_window\(void\)\s*\{\s*'
                     r'if \(!VM_CONFIG_COMPRESSOR_IS_PRESENT\) \{\s*if \(compressor_kva_window.min_address\) \{\s*vm_compressor_check_reservation\(true\);\s*}\s*return;\s*}',finish)
    assert finish.count('vm_compressor_set_size();') == 1
    assert re.search(r'if \(!compressor_kva_window.min_address \|\|\s*'
                     r'!arm_vm_compressor_window\(virtual_space_start, &lo, &hi\) \|\|\s*'
                     r'lo != compressor_kva_window.min_address \|\| hi != compressor_kva_window.max_address\) \{\s*'
                     r'panic\("compressor window: no verified dedicated VA"\);\s*}\s*'
                     r'vm_compressor_check_reservation\(false\);\s*vm_compressor_set_size\(\);',finish)

if sys.argv[1] == '--patches':
    # CI runs the base branch's checker, which cannot supply a new XNU input.
    # Check the exact added implementation here; run this script with the
    # fully replayed XNU tree separately for the base source ordering audit.
    directory = Path(sys.argv[2])
    def additions(name):
        return '\n'.join(line[1:] for line in (directory/name).read_text().splitlines()
                         if line.startswith('+') and not line.startswith('+++'))
    c = additions('vm-the-compressor-and-swap-of-a-Mac-with-16-KiB-pages.patch')
    # Include hunk context for unchanged registrations and function boundaries.
    patch = (directory/'vm-the-compressor-and-swap-of-a-Mac-with-16-KiB-pages.patch').read_text()
    context = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith((' ', '+')))
    check_sizing(context, context)
    k = additions('vm-link-the-kernel-at-the-bottom-of-its-address-space.patch')
    registration = 'STARTUP(EARLY_BOOT, STARTUP_RANK_LAST, vm_compressor_finish_window);'
    assert c.count(registration) == 1
    assert 'vm_compressor_check_reservation(true);' not in k
    assert c.count('vm_compressor_check_reservation(true);') == 1
    assert 'panic("compressor window: cannot establish boot VA reservation")' not in k
    finish = c[c.index('vm_compressor_finish_window(void)'):c.index(registration)]
    check_finish(finish)
    print('PASS added compressor startup registration and mode paths; full XNU ordering audit is separate')
    sys.exit(0)

x=Path(sys.argv[1])
def read(p): return (x/p).read_text()
startup=read('osfmk/kern/startup.h')
ranks={key:int(value,0) for key,value in re.findall(r'(STARTUP_RANK_(?:FIRST|THIRD|MIDDLE|LAST))\s*=\s*(0x[\da-fA-F]+|\d+)',startup)}
assert ranks['STARTUP_RANK_THIRD'] < ranks['STARTUP_RANK_MIDDLE'] < ranks['STARTUP_RANK_LAST']
# Exact subphase enum sequence and registration from compiled source, not model numbers.
enum=startup[startup.index('STARTUP_SUB_KMEM'):startup.index('STARTUP_SUB_LOCKDOWN')]
assert enum.index('STARTUP_SUB_KMEM') < enum.index('STARTUP_SUB_EARLY_BOOT')
p=read('osfmk/vm/vm_pageout.c')
c=read('osfmk/vm/vm_compressor.c')
k=read('osfmk/vm/vm_kern.c')
check_sizing(c, read('osfmk/kern/debug.c'))
m=read('osfmk/arm64/machine_routines.c')
st=read('osfmk/kern/startup.c')
assert 'STARTUP(KMEM, STARTUP_RANK_MIDDLE, vm_config_init);' in p
assert 'STARTUP(EARLY_BOOT, STARTUP_RANK_MIDDLE, ml_adopt_outside_memory);' in m
assert 'STARTUP(EARLY_BOOT, STARTUP_RANK_LAST, vm_compressor_finish_window);' in c
assert 'STARTUP(KMEM, STARTUP_RANK_THIRD, kmem_range_init);' in k
assert 'vm_compressor_check_reservation(true);' not in k
cfg=p[p.index('vm_config_init(void)'):p.index('STARTUP(KMEM, STARTUP_RANK_MIDDLE, vm_config_init);')]
for mode in ('VM_PAGER_DEFAULT','VM_PAGER_COMPRESSOR_WITH_SWAP','VM_PAGER_COMPRESSOR_NO_SWAP','VM_PAGER_NOT_CONFIGURED'):
 assert mode in cfg
assert 'case VM_PAGER_NOT_CONFIGURED:\n\t\tbreak;' in cfg
assert re.search(r'if \(osenvironment_is_diagnostics\(\).*?compressor_is_present = TRUE;.*?return;',cfg,re.S)
assert re.search(r'case VM_PAGER_DEFAULT:.*?case VM_PAGER_COMPRESSOR_WITH_SWAP:.*?compressor_is_present = TRUE;',cfg,re.S)
finish=c[c.index('vm_compressor_finish_window(void)'):c.index('STARTUP(EARLY_BOOT, STARTUP_RANK_LAST, vm_compressor_finish_window);')]
check_finish(finish)
assert 'panic("compressor window: cannot establish boot VA reservation")' not in k
assert st.index('kernel_startup_initialize_upto(STARTUP_SUB_EARLY_BOOT)') < st.index('machine_lockdown();')
print('PASS actual source startup ranks, mode paths and pre-lockdown sealing; source audit only, not executed kernel')
