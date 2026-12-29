# wait until one of the given pids ends (max ~9.5 min), print memory low point
min=99999; end=$((SECONDS+565))
while [ $SECONDS -lt $end ]; do
  l=$(tasklist //FI "IMAGENAME eq agy.exe" //NH)
  for p in "$@"; do echo "$l" | grep -q " $p " || { echo "ended $p"; done=1; }; done
  [ -n "$done" ] && break; sleep 15
done
date +%T; powershell -NoProfile -Command '"free MB " + [int]((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1024)'
