#!/usr/bin/env bash
# Wait for a running process (Windows PID) while giving the Docker VM's file cache back to Windows.
while tasklist //FI "PID eq $1" //NH 2>/dev/null | grep -q " $1 "; do
    MSYS_NO_PATHCONV=1 docker run --rm --privileged redis:7.2.11-alpine sh -c 'echo 1 > /proc/sys/vm/drop_caches'
    sleep 20
done
docker images --format '{{.Repository}}:{{.Tag}} {{.Size}} {{.CreatedSince}}' | grep atinlabel
