"""
Process Book - unified pipeline from source PDF to Kindle Scribe PDF + Obsidian markdown.

Orchestrator for the kindle-pipeline. Subprocess-calls each agent-tool-* CLI in sequence:
  source PDF -> Marker OCR -> scan-figures -> book-builder PDF + Obsidian export.

Usage:
    process-book --book polanyi
    process-book --all
    process-book --book scott --skip-marker
    process-book --book scott --scan-only

Configuration: a per-user `books.json` in the current working directory (or pointed to via
`--config`). See `books.example.json` for the schema. Real source paths are user-local and
gitignored from this repo.

Required tools on PATH (each from a sibling agent-tool-* repo):
    marker_single, scan-figures, book-builder

Optional tools (used downstream by hand-edited variants of this orchestrator):
    clean-markdown, strip-back-matter, strip-marker-artifacts,
    llm-proofreader, crop-flagged-blocks, reinsert-blocks, split-and-process,
    prose-quality, scrape-sources
"""

import argparse
import io
import json
import os
import subprocess
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Defaults. Override with env vars if the per-user layout differs.
# ---------------------------------------------------------------------------
BASE_DIR = os.environ.get("KINDLE_PIPELINE_BASE_DIR", os.getcwd())
MARKER_OUTPUT_BASE = os.environ.get(
    "KINDLE_PIPELINE_MARKER_OUTPUT", os.path.join(BASE_DIR, "marker_output")
)
MANIFESTS_DIR = os.environ.get(
    "KINDLE_PIPELINE_MANIFESTS_DIR", os.path.join(BASE_DIR, "manifests")
)


def load_config(books_json_path):
    with open(books_json_path, "r", encoding="utf-8") as f:
        return json.load(f)


def run_marker(source_pdf, output_dir):
    """Run marker_single on a PDF."""
    os.makedirs(output_dir, exist_ok=True)
    print(f"\n{'='*60}")
    print(f"Running Marker on: {os.path.basename(source_pdf)}")
    print(f"Output: {output_dir}")
    print(f"{'='*60}\n")

    start = time.time()
    result = subprocess.run(
        ["marker_single", source_pdf, "--output_dir", output_dir],
        capture_output=False,
        text=True,
    )
    elapsed = time.time() - start
    minutes = elapsed / 60

    if result.returncode != 0:
        print(f"WARNING: Marker exited with code {result.returncode}")

    print(f"\nMarker completed in {minutes:.1f} minutes")
    return result.returncode == 0


def find_marker_output(output_dir):
    """Find the markdown file and images dir in Marker's output."""
    md_path = None
    images_dir = None

    # Marker may create a subdirectory with the PDF name
    for root, dirs, files in os.walk(output_dir):
        for f in files:
            if f.endswith(".md"):
                md_path = os.path.join(root, f)
        for d in dirs:
            if d.lower() == "images":
                images_dir = os.path.join(root, d)

    # Also check for images in the same dir as the markdown
    if md_path and not images_dir:
        parent = os.path.dirname(md_path)
        candidate = os.path.join(parent, "images")
        if os.path.isdir(candidate):
            images_dir = candidate
        else:
            # Marker may put images directly alongside the .md file
            has_images = any(
                f.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".bmp"))
                for f in os.listdir(parent)
            )
            if has_images:
                images_dir = parent

    return md_path, images_dir


def run_scan_figures(source_pdf, images_dir, manifest_path, book_title):
    """Subprocess-call the `scan-figures` CLI."""
    os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
    cmd = ["scan-figures", source_pdf, "--output", manifest_path, "--title", book_title]
    if images_dir:
        cmd.extend(["--marker-dir", images_dir])
    print(f"\n[scan-figures] {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=False, text=True)
    if result.returncode != 0:
        print(f"WARNING: scan-figures exited with code {result.returncode}")
    return result.returncode == 0


def run_book_builder(books_json_path, book_key, md_path, images_dir, mode=None):
    """Subprocess-call the `book-builder` CLI.

    mode: None (both pdf+md), 'pdf' (--pdf-only), or 'md' (--md-only).
    """
    cmd = ["book-builder", md_path, "--config", books_json_path, "--book", book_key]
    if images_dir:
        cmd.extend(["--images-dir", images_dir])
    if mode == "pdf":
        cmd.append("--pdf-only")
    elif mode == "md":
        cmd.append("--md-only")
    print(f"\n[book-builder] {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=False, text=True)
    if result.returncode != 0:
        print(f"WARNING: book-builder exited with code {result.returncode}")
    return result.returncode == 0


def process_single_book(book_key, config, books_json_path, skip_marker=False, scan_only=False):
    """Process a single book through the full pipeline."""
    print(f"\n{'#'*60}")
    print(f"# Processing: {config['title']}")
    print(f"# Author: {config['author']}")
    print(f"# Source: {os.path.basename(config['source'])}")
    print(f"{'#'*60}")

    source_pdf = config["source"]
    if not os.path.exists(source_pdf):
        print(f"ERROR: Source PDF not found: {source_pdf}")
        return False

    marker_dir = os.path.join(MARKER_OUTPUT_BASE, book_key)

    # Step 1: Run Marker
    if not skip_marker:
        # Check if output already exists
        md_path, _ = find_marker_output(marker_dir)
        if md_path:
            print(f"Marker output already exists: {md_path}")
            print("Use --skip-marker to skip, or delete the output directory to re-run.")
            resp = input("Re-run Marker? [y/N]: ").strip().lower()
            if resp != "y":
                skip_marker = True

        if not skip_marker:
            success = run_marker(source_pdf, marker_dir)
            if not success:
                print("Marker failed. Check output above for errors.")
                return False

    # Find Marker output
    md_path, images_dir = find_marker_output(marker_dir)
    if not md_path:
        print(f"ERROR: No markdown found in {marker_dir}")
        print("Run without --skip-marker to generate Marker output first.")
        return False

    print("\nMarker output found:")
    print(f"  Markdown: {md_path}")
    print(f"  Images dir: {images_dir or 'none'}")

    # Step 2: Scan figures (subprocess: scan-figures)
    manifest_path = os.path.join(MANIFESTS_DIR, f"{config['title']}_figures.md")
    ok = run_scan_figures(source_pdf, images_dir, manifest_path, config["title"])
    if not ok:
        print("scan-figures failed.")
        return False

    if scan_only:
        print(f"\nScan complete. Manifest at: {manifest_path}")
        return True

    # Step 3: Build Kindle Scribe PDF (subprocess: book-builder --pdf-only)
    ok = run_book_builder(books_json_path, book_key, md_path, images_dir, mode="pdf")
    if not ok:
        print("book-builder (pdf) failed.")
        return False

    # Step 4: Export Obsidian markdown (subprocess: book-builder --md-only)
    ok = run_book_builder(books_json_path, book_key, md_path, images_dir, mode="md")
    if not ok:
        print("book-builder (md) failed.")
        return False

    # Summary
    print(f"\n{'='*60}")
    print(f"COMPLETE: {config['title']}")
    print(f"  Manifest: {manifest_path}")
    print("  PDF + markdown produced by book-builder (paths printed above).")
    print(f"{'='*60}\n")

    return True


def main():
    parser = argparse.ArgumentParser(description="Process books to Kindle Scribe PDFs")
    parser.add_argument("--book", help="Book key from books.json (e.g., 'polanyi')")
    parser.add_argument("--all", action="store_true", help="Process all books")
    parser.add_argument(
        "--skip-marker",
        action="store_true",
        help="Skip Marker extraction (use existing output)",
    )
    parser.add_argument(
        "--scan-only",
        action="store_true",
        help="Only run figure scan, skip PDF/markdown generation",
    )
    parser.add_argument("--list", action="store_true", help="List available books")
    parser.add_argument(
        "--config",
        default=os.path.join(os.getcwd(), "books.json"),
        help="Path to books.json (default: ./books.json)",
    )
    args = parser.parse_args()

    books_json_path = args.config
    if not os.path.exists(books_json_path):
        print(f"ERROR: books.json not found at {books_json_path}")
        print("Copy books.example.json to books.json and fill in source paths.")
        sys.exit(1)

    books = load_config(books_json_path)

    if args.list:
        print("Available books:")
        for key, cfg in books.items():
            scanned = " [SCANNED]" if cfg.get("scanned") else ""
            print(f"  {key:15s} - {cfg['title']} by {cfg['author']}{scanned}")
        return

    if not args.book and not args.all:
        parser.print_help()
        return

    if args.all:
        # Process in recommended order
        order = ["polanyi", "suchman", "hochschild", "bowker", "perrow", "scott"]
        for key in order:
            if key in books:
                process_single_book(
                    key, books[key], books_json_path, args.skip_marker, args.scan_only
                )
    else:
        if args.book not in books:
            print(f"Unknown book: {args.book}")
            print(f"Available: {', '.join(books.keys())}")
            return
        process_single_book(
            args.book,
            books[args.book],
            books_json_path,
            args.skip_marker,
            args.scan_only,
        )


if __name__ == "__main__":
    main()
