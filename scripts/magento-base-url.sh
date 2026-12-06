#!/usr/bin/env bash
set -e

if [[ $# -ne 2 ]]; then
    echo "Usage: ${0##*/} <container> <port>" >&2
    exit 2
fi

container=$1
port=$2
base_url="http://${MAGENTO_BASE_HOST:-host.docker.internal}:$port/"
magento=(docker exec -u www-data -w /var/www/magento2 "$container" php bin/magento)

echo "Configuring Magento base URL for $container: $base_url"
"${magento[@]}" config:set web/unsecure/base_url "$base_url"
"${magento[@]}" config:set web/secure/base_url "$base_url"
"${magento[@]}" cache:clean config block_html full_page
