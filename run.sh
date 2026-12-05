#!/bin/bash
# 启动服务（在 serve/ 目录下执行）
#   bash run.sh                默认 8848
#   bash run.sh 8850           指定端口
#   AUTO_UPDATE=0 bash run.sh  关闭每日自动更新
#   UPDATE_HOUR=15 UPDATE_MINUTE=40 bash run.sh   自定义自动更新时间
set -e
cd "$(dirname "$0")"

PORT="${1:-8848}"
export UPDATE_HOUR="${UPDATE_HOUR:-15}"
export UPDATE_MINUTE="${UPDATE_MINUTE:-40}"
export AUTO_UPDATE="${AUTO_UPDATE:-1}"

# 没有数据时提示先初始化
if [ ! -d data/enriched ] || [ -z "$(ls -A data/enriched 2>/dev/null)" ]; then
  echo "⚠ 还没有数据，请先运行:  python3 scripts/bootstrap.py"
  echo "  (只做快速验证可加 --limit 200)"
fi

echo "启动: http://0.0.0.0:${PORT}/  | 每日自动更新: ${AUTO_UPDATE} ${UPDATE_HOUR}:${UPDATE_MINUTE}"
exec python3 -m api.server --host 0.0.0.0 --port "${PORT}"

