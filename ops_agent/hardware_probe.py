"""Linux SSH probe. Only the local OpsPilot process needs Python."""
import csv
import re
import shlex

SCRIPT = r"""
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
exec 2>/dev/null
value() { v=; read -r v < "$1" || v=-; printf '%s' "$v"; }
echo opspilot-1
samples=0
peak=-1
for d in /sys/class/hwmon/hwmon* /sys/class/thermal/thermal_zone*; do
    [ -d "$d" ] || continue
    case "$d" in
        */hwmon*) kind=$(value "$d/name"); set -- "$d"/temp*_input ;;
        *) kind=$(value "$d/type"); set -- "$d/temp" ;;
    esac
    case "$kind" in coretemp|k10temp|zenpower|cpu*|x86_pkg_temp) ;; *) continue ;; esac
    for f do
        t=$(value "$f")
        if [ "$t" -gt "$peak" ]; then peak=$t; sensor=$f; fi
        [ "$t" -ge 0 ] && samples=$((samples + 1))
    done
done
[ "$peak" -ge 0 ] && echo temp "$peak" "$sensor" "$samples"
echo load "$(value /proc/loadavg)"
echo before "$(value /proc/stat)"
sleep 1
echo after "$(value /proc/stat)"
set -- /sys/devices/system/cpu/cpu[0-9]*
[ -d "$1" ] && echo cpus "$#"
bounded() { timeout -k 1 "$@"; }
gpu=no_driver_metrics
if command -v nvidia-smi >/dev/null; then
    if command -v timeout >/dev/null; then
        if rows=$(bounded 4 nvidia-smi --query-gpu=index,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw --format=csv,noheader,nounits); then
            printf '%s\n' "$rows" | while IFS= read -r row; do echo gpu "$row"; done
        else gpu=query_failed; fi
    else gpu=timeout_missing; fi
fi
echo gpu_status "$gpu"
for d in /sys/class/drm/card[0-9]*; do
    [ -r "$d/device/vendor" ] || continue
    case "$d" in *-*) continue ;; esac
    echo card "${d##*/}" "$(value "$d/device/vendor")" "$(value "$d/device/gpu_busy_percent")" "$(value "$d/device/mem_info_vram_used")" "$(value "$d/device/mem_info_vram_total")"
done
count=0
skipped=0
for d in /sys/block/*; do
    name=${d##*/}
    case "$name" in sd*|hd*|nvme*n*|vd*|xvd*|mmcblk[0-9]) ;; *) continue ;; esac
    count=$((count+1))
    if [ "$count" -gt 8 ]; then skipped=$((skipped+1)); continue; fi
    echo disk "$name" "$(value "$d/size")" "$(value "$d/ro")" "$(value "$d/device/state")"
    if ! command -v smartctl >/dev/null; then echo issue smartctl_missing
    elif ! command -v timeout >/dev/null; then echo issue timeout_missing
    elif ! command -v awk >/dev/null; then echo issue awk_missing
    elif [ ! -r "/dev/$name" ]; then echo issue permission_or_device_unavailable
    else
        bounded 1 smartctl -H -A "/dev/$name" | awk '
            /overall-health|SMART Health Status/ {print "health", $NF}
            /^Percentage Used:/ {print "wear", $3}
            /^Critical Warning:/ {print "warning", $3}
            /^Media and Data Integrity Errors:/ {print "errors", $6}
            /^Temperature:/ {print "degrees", $2}
            /^Current Drive Temperature:/ {print "degrees", $4}
            $1 == 194 {print "degrees", $10}
        '
    fi
done
echo end "$skipped"
"""
PROBE_COMMAND = "sh -c " + shlex.quote(SCRIPT)


def number(s):
    return int(s) if s.isdigit() else None


def parse(output):
    lines = output.strip().splitlines()
    if not lines or lines[0] != "opspilot-1" or not lines[-1].startswith("end "):
        raise ValueError("incomplete probe")
    cpu = {"error": "no_readable_cpu_sensor"}
    system, disks, gpu, cards = {}, [], [], []
    gpu_issue = "no_driver_metrics"
    before = []
    for line in lines:
        key, _, raw = line.partition(" ")
        fields = raw.split()
        if key == "temp" and len(fields) == 3:
            cpu = dict(peak_c=int(fields[0])/1000, sensor=fields[1], samples=int(fields[2]))
        elif key == "load" and re.fullmatch(r"[0-9]+[.][0-9]+", fields[0]):
            system["load1"] = float(fields[0])
        elif key == "cpus":
            system["cpus"] = number(raw)
        elif key in ("before", "after") and fields[:1] == ["cpu"] and len(fields) >= 6:
            times = list(map(int, fields[1:9]))
            if key == "before":
                before = times
            elif before:
                total = sum(times) - sum(before)
                idle = times[3] - before[3]
                wait = max(0, times[4] - before[4])
                if total > 0:
                    system.update(cpu_busy_pct=round(100*(total-idle-wait)/total, 1),
                                  iowait_pct=round(100*wait/total, 1))
        elif key == "gpu_status":
            gpu_issue = raw
        elif key == "gpu":
            row = next(csv.reader([raw], skipinitialspace=True))
            if len(row) == 6 and row[0].isdigit():
                idx, temp, util, used, total, watts = row
                gpu.append(dict(index=int(idx), temp_c=number(temp), util_pct=number(util),
                                used_mib=number(used), total_mib=number(total),
                                watts=float(watts) if re.fullmatch(r"[0-9]+([.][0-9]+)?", watts) else None))
        elif key == "card" and len(fields) == 5:
            name, vendor, busy, used, total = fields
            cards.append(dict(card=name, vendor_id=vendor, util_pct=number(busy),
                              used_mib=int(used)//1048576 if used.isdigit() else None,
                              total_mib=int(total)//1048576 if total.isdigit() else None,
                              error=gpu_issue))
        elif key == "disk" and len(fields) >= 4:
            name, size, ro, state = fields[:4]
            disk = dict(device=name, size_gib=round(int(size)/2097152, 1) if size.isdigit() else None,
                        read_only=number(ro), state=state, passed=None,
                        error="smart_unavailable_or_timeout")
            disks.append(disk)
        elif disks and key == "issue":
            disk["error"] = raw
        elif disks and key == "health" and raw in ("PASSED", "OK", "FAILED!", "FAILED"):
            disk["passed"] = raw in ("PASSED", "OK")
            disk.pop("error", None)
        elif disks and key == "warning" and re.fullmatch(r"0x[0-9a-fA-F]+", raw):
            disk["critical_warning"] = int(raw, 16)
        elif disks and key in ("wear", "errors", "degrees"):
            attr = {"wear": "used_pct", "errors": "media_errors", "degrees": "temp_c"}[key]
            disk[attr] = number(raw.rstrip("%").replace(",", ""))
    skipped = int(lines[-1].split()[1])
    if skipped:
        disks.append({"skipped": skipped})
    if "cpu_busy_pct" not in system:
        system["error"] = "cpu_sample_unavailable"
    return dict(cpu=cpu, system=system, disks=disks or [{"error": "no_supported_disk"}],
                gpu=gpu or cards or [{"error": gpu_issue}])
