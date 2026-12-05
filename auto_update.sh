#!/bin/bash
# 单独跑一次更新（给 cron 用；服务里的「更新数据」按钮走同一套 core.update）
#   bash auto_update.sh                # 全流程
#   bash auto_update.sh raw,enrich     # 只跑某几段
#
# cron 示例（工作日 15:40）:
#   40 15 * * 1-5 /path/to/serve/auto_update.sh >> /path/to/serve/data/logs/cron.log 2>&1
set -e
cd "$(dirname "$0")"

STAGES="${1:-raw,enrich,candidates,signals,xlsx}"
mkdir -p data/logs
echo "[$(date '+%F %T')] auto_update 开始: ${STAGES}"
python3 scripts/update.py --stages "${STAGES}"
echo "[$(date '+%F %T')] auto_update 结束"

