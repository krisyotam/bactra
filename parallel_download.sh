#!/bin/bash
# Parallel download of bactra.org from Wayback Machine

cd /home/krisyotam/Dev/bactra

download_url() {
    url="$1"

    # Convert URL to local path
    local_path=$(echo "$url" | sed 's|http://bactra.org||' | sed 's|^/||')

    # Handle directory URLs
    if [[ "$local_path" == "" ]] || [[ "$local_path" == "/" ]]; then
        local_path="index.html"
    elif [[ "$local_path" == */ ]]; then
        local_path="${local_path}index.html"
    fi

    # Create directory structure
    dir_path=$(dirname "site/$local_path")
    mkdir -p "$dir_path"

    # Skip if file already exists and not empty
    if [[ -f "site/$local_path" ]] && [[ -s "site/$local_path" ]]; then
        return
    fi

    # Build Wayback Machine URL
    wayback_url="https://web.archive.org/web/2id_/${url}"

    # Download with curl
    curl -sL --max-time 30 -o "site/$local_path" "$wayback_url" 2>/dev/null
}

export -f download_url

echo "Starting parallel download of $(wc -l < clean_urls.txt) URLs with 20 parallel connections..."

# Use -d for newline delimiter instead of xargs default
cat clean_urls.txt | xargs -d '\n' -P 20 -I {} bash -c 'download_url "$@"' _ {}

echo "Download complete!"
