# Common Windows bugcheck (blue-screen) codes

Quick decode for the codes returned by `get_bugcheck_events`. Only the hex after
`0x` matters; leading zeros are normalized (e.g. `0x000000D1` → `0xD1`).

| Code | Name | Usually means |
|------|------|---------------|
| 0xA  | IRQL_NOT_LESS_OR_EQUAL            | Kernel/driver accessed invalid memory at a bad IRQL — often a driver. |
| 0xD1 | DRIVER_IRQL_NOT_LESS_OR_EQUAL     | Driver touched paged memory at elevated IRQL — **driver fault**. |
| 0x9F | DRIVER_POWER_STATE_FAILURE        | Driver stuck during a power transition (sleep/wake). |
| 0x3B | SYSTEM_SERVICE_EXCEPTION          | Exception in a kernel routine; often video/AV driver. |
| 0x1A | MEMORY_MANAGEMENT                 | Bad RAM / page-table corruption — test memory. |
| 0x50 | PAGE_FAULT_IN_NONPAGED_AREA       | Invalid memory access; driver or faulty RAM. |
| 0x7E | SYSTEM_THREAD_EXCEPTION_NOT_HANDLED | A thread threw an unhandled exception — driver. |
| 0x139| KERNEL_SECURITY_CHECK_FAILURE     | Heap/corruption guard fired; driver or corruption. |
| 0xC2 | BAD_POOL_CALLER                   | Bad pool request — driver. |
| 0xEF | CRITICAL_PROCESS_DIED             | A critical process (wininit/csrss) died — system corruption. |
| 0xFC | ATTEMPTED_EXECUTE_OF_NOEXECUTE_MEMORY | Tried to execute non-exec memory — driver. |
| 0x19 | BAD_POOL_HEADER                   | Pool header corruption — driver/RAM. |
| 0x24 | NTFS_FILE_SYSTEM                  | File-system/disk issue — check disk health, run chkdsk. |
| 0x7B | INACCESSIBLE_BOOT_DEVICE          | Boot driver/controller failed to init — storage driver/BIOS. |
| 0x44 | MULTIPLE_IRP_COMPLETE_REQUESTS    | A driver completed an IRP twice — driver. |

## Reading the parameters
The 4 parameters are code-specific; often one of them is the **faulting address**,
which `parse_minidump` maps to the faulting module. Don't over-interpret params —
let `parse_minidump` name the module.

## First steps for any repeating bugcheck
1. Identify the repeating code → category above (driver vs memory vs disk).
2. `parse_minidump` the latest dump → faulting module.
3. **Driver class:** update/rollback/disable that driver.
   **Memory class:** run Windows Memory Diagnostic.
   **Disk class:** `get_disk_health` + `chkdsk`.
