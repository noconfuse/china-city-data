#!/usr/bin/env bash
# 手动部署到已连接的 Cloudflare Pages 项目。
# 用法：
#   MAP_KEY=你的腾讯地图key ./deploy.sh
#
# 设置 MAP_KEY 后，脚本会：
#   1. node build.js 构建 dist/
#   2. wrangler pages deploy dist --project-name china-city-data
#
# 日常如果已经连好 GitHub 自动部署，只需 git push origin main，不需要跑本脚本。

set -euo pipefail
cd "$(dirname "$0")"

if [[ -z "${MAP_KEY:-}" ]]; then
  echo "deploy.sh: 请先设置 MAP_KEY 环境变量。" >&2
  echo "示例：MAP_KEY=你的key ./deploy.sh" >&2
  exit 1
fi

node build.js
npx --yes wrangler pages deploy dist --project-name china-city-data
