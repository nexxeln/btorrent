#!/usr/bin/env bash
# Runs the jobs of .github/workflows/check.yml on this machine, so that they need none of GitHub's minutes.
#   checks.sh COMMIT RESULTS [JOB]...
# COMMIT is a full hash or a branch. Each job gets a clean clone of it and runs the scripts it names in that
# commit's workflow, all of them even when one fails. The first job runs beside the others, except for the one that
# compares with libtorrent: that has the machine to itself, since it looks at when things happen. RESULTS is a
# folder: results.tsv there gets a line for the commit, and COMMIT/ the whole log of each script that failed.
# Exits 1 when a job failed. The workflow lists the Ubuntu packages. Without btrfs in the kernel it needs those of
# disk/check/vm.sh too.
set -euo pipefail
[ $# -ge 2 ] || { sed -n '2,10s/^# \{0,1\}//p' "$0"; exit 2; }
from=$(git -C "$(dirname "$0")" remote get-url origin)
mkdir -p "$2"
results=$(realpath "$2") ref=$1
shift 2
# In a folder on a disk, since some checks measure one.
cache=${XDG_CACHE_HOME:-$HOME/.cache}
mkdir -p "$cache/btorrent-libtorrent-2.1.2"
work=$(mktemp -d -p "$cache" btorrent-checks.XXXX)
trap 'chmod -R u+w "$work"; rm -rf "$work"' EXIT
clone() { # FOLDER REF
  git init -q "$1"
  git -C "$1" remote add origin "$from"
  git -C "$1" fetch -q --depth 1 origin "$2"
  git -C "$1" checkout -q --detach FETCH_HEAD
}
clone "$work/tree" "$ref"
cd "$work/tree"
commit=$(git rev-parse HEAD)
export CI=true PATH=$HOME/.blood/bin:$PATH BLOOD_CC=${BLOOD_CC:-clang-20}
unset LIBTORRENT
# offline.sh needs a network namespace.
[ ! -e /proc/sys/kernel/apparmor_restrict_unprivileged_userns ] || sudo sysctl -qw kernel.apparmor_restrict_unprivileged_userns=0

workflow=.github/workflows/check.yml
mapfile -t all < <(awk '/^jobs:/ { on = 1; next } on && /^  [a-z]+:$/ { sub(/:/, "", $1); print $1 }' $workflow)
steps() { awk -v job="$1:" '/^  [a-z]+:$/ { here = $1 == job } here && /^      - run: (\.\/|bash )[^ ]*\.sh$/ { sub(/^ *- run: /, ""); print }' $workflow; }

# The names of what failed in a log, or the script's own when it names nothing.
failed() { # LOG SCRIPT
  local names
  names=$(awk '
    / \(depth [0-9]+, [A-Za-z]+\) unprepared$/ { next }
    / \(depth [0-9]+, [A-Za-z]+\)/ { name = $0; sub(/ \(depth [0-9]+, [A-Za-z]+\).*/, "", name); next }
    /^  rerun: blood test / && name { print name; name = ""; next }
    /^refused / { sub(/^refused /, ""); sub(/: \[.*/, ""); print; next }
    /^FAILED +[0-9.]+ s  / { sub(/^FAILED +[0-9.]+ s  /, ""); print }' "$1" | sort -u | paste -sd';' | sed 's/;/; /g')
  echo "$2${names:+: $names}"
}

run_job() { # JOB
  local job=$1 began=$SECONDS result=pass run script log since code
  clone "$work/$job" "$commit"
  cd "$work/$job"
  # libtorrent is built once, by the first run that needs it.
  mkdir -p .blood
  ln -s "$cache/btorrent-libtorrent-2.1.2" .blood/libtorrent-2.1.2
  : > "$work/$job.failed"
  if ! blood pkg fetch > "$work/$job.fetch" 2>&1; then cat "$work/$job.fetch"; return 1; fi
  mapfile -t scripts < <(steps "$job")
  [ ${#scripts[@]} != 0 ] || { result=fail; echo "$job runs no script" >> "$work/$job.failed"; }
  for run in "${scripts[@]}"; do
    script=${run#bash } script=${script#./}
    if [ "$script" = disk/check/run.sh ] && ! grep -qw btrfs /proc/filesystems && ! sudo modprobe btrfs 2>/dev/null; then run="bash disk/check/vm.sh"; fi
    log=$work/$job.log since=$SECONDS code=0
    timeout -k 10 3600 $run > "$log" 2>&1 < /dev/null || code=$?
    echo "$(date -u +%T) ${commit:0:9} $job $script: exit $code, $((SECONDS - since)) s"
    [ $code != 0 ] || continue
    result=fail
    failed "$log" "$script" >> "$work/$job.failed"
    mkdir -p "$results/${commit:0:9}"
    { echo "$run at $commit: exit $code after $((SECONDS - since)) s"; cat "$log"; } > "$results/${commit:0:9}/${script//\//-}.log"
  done
  echo "$job $((SECONDS - began)) s" > "$work/$job.took"
  echo $result > "$work/$job.result"
}

start=$(date -u +%FT%TZ)
chosen=() beside=() alone=()
for job in "${all[@]}"; do
  if [ $# = 0 ] || [[ " $* " == *" $job "* ]]; then chosen+=("$job"); fi
done
for job in "${chosen[@]:1}"; do
  if [[ "$(steps "$job")" == *libtorrent.sh* ]]; then alone+=("$job"); else beside+=("$job"); fi
done
(run_job "${chosen[0]}") & first=$!
# The first job's tests look at the clock, so the others only get the processors when it leaves them free.
for job in ${beside[@]+"${beside[@]}"}; do (renice -n 19 $BASHPID >/dev/null; run_job "$job"); done
wait $first
for job in ${alone[@]+"${alone[@]}"}; do (run_job "$job"); done

line= status=0
for job in "${all[@]}"; do
  result=$(cat "$work/$job.result" 2>/dev/null || echo -)
  line+=$'\t'$result
  [ "$result" != fail ] || status=1
done
bad=$(cd "$work" && for job in "${chosen[@]}"; do cat "$job.failed"; done | paste -sd'|' | sed 's/|/ | /g')
took=$(cd "$work" && for job in "${chosen[@]}"; do cat "$job.took"; done | paste -sd',' | sed 's/,/, /g')

# The count stands by itself, also when a test fails before check.sh gets to it.
count=$(blood build btorrent.parity.main -o "$work/parity" >/dev/null 2>&1 && "$work/parity" || true)
parity=$(sed -nE 's/^parity: .*\(([0-9]+) of ([0-9]+) verified, ([0-9]+) more built\)$/\1 \2 \3/p' <<< "$count")
read -r verified rows built <<< "${parity:-- - -}"
missing=-
[ "$rows" = - ] || missing=$((rows - verified - built))
[ -e "$results/results.tsv" ] || printf 'commit\tstart\tend\t%s\tverified\tbuilt\tmissing\tfailing\ttook\n' "$(printf '%s\n' "${all[@]}" | paste -sd'\t')" > "$results/results.tsv"
printf '%s\t%s\t%s%s\t%s\t%s\t%s\t%s\t%s\n' "$commit" "$start" "$(date -u +%FT%TZ)" "$line" "$verified" "$built" "$missing" "$bad" "$took" | tee -a "$results/results.tsv"
exit $status
