# push the current commit and update the server; waits for the end
: "${ATINLABEL_HOST:?address of the server}"
cd "$(dirname "$0")/../.."; git push -q ssh://server183/mnt/atin/atinlabel HEAD:develop 2>&1 | tail -3
ssh server183 'cd /mnt/atin/atinlabel && docker ps -a --format "{{.Names}}|{{.Image}}|{{.ID}}" | grep -v atinlabel | sort > .git/services-before.txt; (ATINLABEL_HOST='"$ATINLABEL_HOST"' setsid nohup ./deploy.sh > .git/deploy-last.log 2>&1 < /dev/null; echo "exit $?" >> .git/deploy-last.log) > /dev/null 2>&1 &'
sleep 20; for i in $(seq 52); do o=$(ssh server183 'tail -1 /mnt/atin/atinlabel/.git/deploy-last.log'); case "$o" in exit*) break;; esac; sleep 10; done
ssh server183 'cd /mnt/atin/atinlabel; grep -E "^\[(OK|ERR|WARN)|^Release|^exit" .git/deploy-last.log | tail -12; docker ps -a --format "{{.Names}}|{{.Image}}|{{.ID}}" | grep -v atinlabel | sort | diff - .git/services-before.txt && echo others same'
