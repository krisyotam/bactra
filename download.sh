#!/bin/bash
# Download bactra.org from Wayback Machine

cd /home/krisyotam/Dev/bactra
mkdir -p site

# Read URL list and download each
total=$(wc -l < url_list.txt)
count=0

while IFS= read -r url; do
    count=$((count + 1))

    # Convert URL to local path
    local_path=$(echo "$url" | sed 's|http://bactra.org||' | sed 's|^/||')

    # Handle directory URLs (ending with /)
    if [[ "$local_path" == "" ]] || [[ "$local_path" == "/" ]]; then
        local_path="index.html"
    elif [[ "$local_path" == */ ]]; then
        local_path="${local_path}index.html"
    fi

    # Create directory structure
    dir_path=$(dirname "site/$local_path")
    mkdir -p "$dir_path"

    # Skip if file already exists
    if [[ -f "site/$local_path" ]]; then
        continue
    fi

    # Build Wayback Machine URL
    wayback_url="https://web.archive.org/web/2id_/${url}"

    # Download with wget
    echo "[$count/$total] Downloading: $local_path"
    wget -q --timeout=30 -O "site/$local_path" "$wayback_url" 2>/dev/null

    # Small delay to be nice to archive.org
    sleep 0.2
done < url_list.txt

echo "Download complete!"
