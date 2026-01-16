from playwright.sync_api import sync_playwright
import time
import os
import subprocess
import sys
import shutil
import csv
from datetime import datetime
from urllib.parse import urljoin

# 🔴 CHANGE THIS - Path to Chrome user data directory (parent of profiles)
# NOTE: Due to Chrome policy, we can't use the default Chrome profile directly.
# We'll create a separate profile directory that copies your Chrome profile
CHROME_USER_DATA_DIR = (
    "/Users/subashrijal/Library/Application Support/Google/Chrome"
)

# Separate profile directory for automation (will be created if doesn't exist)
AUTOMATION_PROFILE_DIR = os.path.join(
    os.path.expanduser("~"),
    "Library/Application Support/Google/Chrome_Automation"
)

# Path to actual Chrome browser (not Chrome for Testing)
CHROME_EXECUTABLE_PATH = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
)

# Output directory for CSV files
OUTPUT_DIR = "scraped_data"


def captcha_present(page):
    return (
        page.locator("iframe[src*='captcha']").count() > 0
        or page.locator("iframe[src*='hcaptcha']").count() > 0
        or page.locator("text=Verify you are human").count() > 0
    )


def scrape_table_data(page):
    """Extract table data and convert to JSON format"""
    try:
        # Find all visible tables (skip hidden ones)
        all_tables = page.locator("table")
        table_count = all_tables.count()
        
        if table_count == 0:
            print("   ❌ No tables found on the page")
            return None
        
        print(f"   Found {table_count} table(s), finding the data table...")
        
        # Find the best table (visible, not hidden, has data)
        best_table = None
        best_table_index = -1
        max_data_rows = 0
        
        for i in range(table_count):
            table = all_tables.nth(i)
            try:
                # Skip hidden tables
                is_visible = table.is_visible()
                table_class = table.get_attribute("class") or ""
                table_id = table.get_attribute("id") or ""
                
                # Skip if hidden or is a progress/loading table
                if not is_visible or "hidden" in table_class.lower() or "progress" in table_id.lower() or "showProgress" in table_id:
                    print(f"   Skipping table {i+1} (hidden or loading table)")
                    continue
                
                # Check if this table has data rows
                # Try tbody first
                tbody_rows = table.locator("tbody tr")
                row_count = tbody_rows.count()
                
                # If no tbody, check all rows
                if row_count == 0:
                    all_rows = table.locator("tr")
                    row_count = all_rows.count()
                    # Subtract header row if thead exists
                    thead = table.locator("thead")
                    if thead.count() > 0:
                        row_count = max(0, row_count - 1)
                
                print(f"   Table {i+1}: {row_count} rows, visible={is_visible}")
                
                if row_count > max_data_rows:
                    max_data_rows = row_count
                    best_table = table
                    best_table_index = i
            except Exception as e:
                print(f"   Error checking table {i+1}: {e}")
                continue
        
        if best_table is None:
            print("   ❌ No suitable data table found (all tables are hidden or empty)")
            return None
        
        print(f"   ✅ Using table {best_table_index + 1} with {max_data_rows} rows")
        table = best_table
        
        # Get table headers
        headers = []
        
        # Try thead first
        thead = table.locator("thead")
        if thead.count() > 0:
            header_cells = thead.locator("th, td")
            header_count = header_cells.count()
            for i in range(header_count):
                header_text = header_cells.nth(i).inner_text().strip()
                if header_text:
                    headers.append(header_text)
                else:
                    headers.append(f"Column_{i+1}")
        
        # If no thead, try first row
        if not headers:
            first_row = table.locator("tr").first
            header_cells = first_row.locator("th, td")
            header_count = header_cells.count()
            for i in range(header_count):
                header_text = header_cells.nth(i).inner_text().strip()
                if header_text:
                    headers.append(header_text)
                else:
                    headers.append(f"Column_{i+1}")
        
        # If still no headers, create generic ones based on column count
        if not headers:
            # Count columns from first data row
            rows = table.locator("tbody tr, tr")
            if rows.count() > 0:
                first_row_cells = rows.first.locator("td, th")
                col_count = first_row_cells.count()
                headers = [f"Column_{i+1}" for i in range(col_count)]
            else:
                print("   ❌ No data rows found in table")
                return None
        
        print(f"   Found {len(headers)} columns: {', '.join(headers[:5])}{'...' if len(headers) > 5 else ''}")
        
        # Get all data rows (skip header row if it's in tbody)
        rows = table.locator("tbody tr")
        if rows.count() == 0:
            # No tbody, get all rows except thead
            rows = table.locator("tr")
        
        total_rows = rows.count()
        print(f"   Scraping {total_rows} rows...")
        
        data = []
        for i in range(total_rows):
            row = rows.nth(i)
            cells = row.locator("td, th")
            cell_count = cells.count()
            
            # Skip if row is empty
            if cell_count == 0:
                continue
            
            row_data = {}
            for j in range(min(cell_count, len(headers))):
                try:
                    cell_text = cells.nth(j).inner_text().strip()
                    row_data[headers[j]] = cell_text
                except Exception:
                    row_data[headers[j]] = ""
            
            # Add any extra cells
            if cell_count > len(headers):
                for j in range(len(headers), cell_count):
                    try:
                        row_data[f"Column_{j+1}"] = cells.nth(j).inner_text().strip()
                    except Exception:
                        row_data[f"Column_{j+1}"] = ""
            
            # Only add rows that have at least some non-empty data
            if row_data and any(v.strip() for v in row_data.values() if v):
                data.append(row_data)
        
        print(f"   ✅ Successfully scraped {len(data)} data rows")
        
        return {
            "scraped_at": datetime.now().isoformat(),
            "headers": headers,
            "total_rows": len(data),
            "data": data
        }
    except Exception as e:
        print(f"⚠️  Error scraping table: {e}")
        import traceback
        traceback.print_exc()
        return None


def scrape_nyscef_table_to_csv(page, page_num):
    """Scrape NYSCEF table and save to CSV, return links to click"""
    try:
        # Find the results table
        table = page.locator("table.NewSearchResults")
        if table.count() == 0:
            print(f"   ❌ Table with class 'NewSearchResults' not found")
            return None, []
        
        table = table.first
        
        # Get headers from thead
        headers = []
        thead = table.locator("thead tr th")
        header_count = thead.count()
        for i in range(header_count):
            header_text = thead.nth(i).inner_text().strip()
            # Clean up header text (remove line breaks)
            header_text = " ".join(header_text.split())
            headers.append(header_text if header_text else f"Column_{i+1}")
        
        if not headers:
            headers = ["Case #", "Received Date", "eFiling Status", "Case Status", "Caption", "Court", "Case Type"]
        
        print(f"   📋 Found {len(headers)} columns")
        
        # Get all data rows
        rows = table.locator("tbody tr")
        total_rows = rows.count()
        print(f"   📊 Found {total_rows} rows")
        
        # Prepare CSV data and collect links
        csv_data = []
        case_links = []
        
        for i in range(total_rows):
            row = rows.nth(i)
            cells = row.locator("td")
            cell_count = cells.count()
            
            # Skip rows with special messages (like "THIS CASE IS NOT AVAILABLE")
            first_cell_text = ""
            if cell_count > 0:
                first_cell_text = cells.nth(0).inner_text().strip()
                if "*****" in first_cell_text or "NOT AVAILABLE" in first_cell_text:
                    continue
            
            # Extract row data
            row_data = {}
            for j in range(min(cell_count, len(headers))):
                cell_text = cells.nth(j).inner_text().strip()
                # Clean up text (replace line breaks with spaces)
                cell_text = " ".join(cell_text.split())
                row_data[headers[j]] = cell_text
            
            # Find case number link in first column
            link = row.locator("td:first-child a").first
            if link.count() > 0:
                href = link.get_attribute("href")
                case_number = link.inner_text().strip()
                if href:
                    # Make absolute URL
                    base_url = page.url
                    absolute_url = urljoin(base_url, href)
                    case_links.append({
                        "case_number": case_number,
                        "url": absolute_url,
                        "row_index": i
                    })
                    row_data["Case Link"] = absolute_url
            
            if row_data:
                csv_data.append(row_data)
        
        # Save to CSV
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        csv_filename = os.path.join(OUTPUT_DIR, f"page_{page_num}.csv")
        
        if csv_data:
            with open(csv_filename, 'w', newline='', encoding='utf-8') as f:
                # Get all unique keys from all rows
                all_keys = set()
                for row in csv_data:
                    all_keys.update(row.keys())
                
                # Ensure headers are in the fieldnames
                fieldnames = headers + [k for k in all_keys if k not in headers]
                
                writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction='ignore')
                writer.writeheader()
                writer.writerows(csv_data)
            
            print(f"   💾 Saved {len(csv_data)} rows to {csv_filename}")
        else:
            print(f"   ⚠️  No data to save")
        
        return csv_data, case_links
    except Exception as e:
        print(f"   ⚠️  Error scraping table: {e}")
        import traceback
        traceback.print_exc()
        return None, []


def click_case_links(context, case_links, max_tabs=10):
    """Click case links to open in new tabs"""
    if not case_links:
        return
    
    print(f"\n🔗 Opening {min(len(case_links), max_tabs)} case links in new tabs...")
    
    for i, link_info in enumerate(case_links[:max_tabs]):
        try:
            case_num = link_info["case_number"]
            url = link_info["url"]
            print(f"   [{i+1}/{min(len(case_links), max_tabs)}] Opening {case_num}...")
            
            # Open in new tab
            new_page = context.new_page()
            new_page.goto(url, timeout=30000)
            time.sleep(1)  # Brief pause between opens
            
        except Exception as e:
            print(f"   ⚠️  Error opening {link_info.get('case_number', 'unknown')}: {e}")
            continue
    
    print(f"   ✅ Opened {min(len(case_links), max_tabs)} tabs")


def get_next_page_link(page):
    """Get the next page link if available"""
    try:
        # Look for pagination links
        next_link = page.locator("a.pageOff").filter(has_text=">>")
        if next_link.count() > 0:
            href = next_link.first.get_attribute("href")
            if href:
                base_url = page.url
                return urljoin(base_url, href)
        
        # Try "Next" link
        next_link = page.locator("a").filter(has_text="Next")
        if next_link.count() > 0:
            href = next_link.first.get_attribute("href")
            if href:
                base_url = page.url
                return urljoin(base_url, href)
        
        return None
    except Exception:
        return None


def check_chrome_closed():
    """Check if Chrome is running and clean up lock file if needed"""
    singleton_lock = os.path.join(CHROME_USER_DATA_DIR, "SingletonLock")
    
    # Check if Chrome process is running
    try:
        result = subprocess.run(
            ["pgrep", "-f", "Google Chrome"],
            capture_output=True,
            text=True
        )
        if result.returncode == 0:
            print("❌ ERROR: Chrome is still running!")
            print("   Please close ALL Chrome windows and try again.")
            print("   You can also check Activity Monitor for 'Google Chrome' processes.")
            return False
    except Exception:
        pass
    
    # Check for lock file
    if os.path.exists(singleton_lock):
        print(f"⚠️  Found lock file: {singleton_lock}")
        print("   Attempting to remove it...")
        try:
            os.remove(singleton_lock)
            print("   ✅ Lock file removed")
        except Exception as e:
            print(f"   ❌ Could not remove lock file: {e}")
            print("   Please close Chrome completely and try again.")
            return False
    
    return True


with sync_playwright() as p:
    print("➡ Checking if Chrome is closed...")
    
    if not check_chrome_closed():
        print("\n❌ Please close Chrome completely and try again.")
        exit(1)
    
    print("✅ Chrome is closed, proceeding...\n")

    # Check if Chrome executable exists
    if not os.path.exists(CHROME_EXECUTABLE_PATH):
        print(f"❌ ERROR: Chrome not found at {CHROME_EXECUTABLE_PATH}")
        print("   Please install Google Chrome or update the path.")
        exit(1)
    
    try:
        print("➡ Launching Chrome...", flush=True)
        print("   ⚠️  Note: Using a separate profile for automation", flush=True)
        print("   This may take 10-30 seconds, please wait...", flush=True)
        
        # Create automation profile directory if it doesn't exist
        os.makedirs(AUTOMATION_PROFILE_DIR, exist_ok=True)
        
        # Try to copy cookies and session from original profile if it exists
        original_default_profile = os.path.join(CHROME_USER_DATA_DIR, "Default")
        automation_default_profile = os.path.join(AUTOMATION_PROFILE_DIR, "Default")
        
        # Copy cookies if original profile exists and automation profile doesn't
        if os.path.exists(original_default_profile) and not os.path.exists(automation_default_profile):
            try:
                print("   📋 Copying profile data (cookies, etc.)...", flush=True)
                # Only copy specific files, not the whole profile
                os.makedirs(automation_default_profile, exist_ok=True)
                cookies_src = os.path.join(original_default_profile, "Cookies")
                cookies_dst = os.path.join(automation_default_profile, "Cookies")
                if os.path.exists(cookies_src):
                    shutil.copy2(cookies_src, cookies_dst)
                    print("   ✅ Cookies copied", flush=True)
            except Exception as e:
                print(f"   ⚠️  Could not copy profile data: {e}", flush=True)
                print("   Continuing with fresh profile...", flush=True)
        
        # Add timeout and additional args to help with launch
        context = p.chromium.launch_persistent_context(
            user_data_dir=AUTOMATION_PROFILE_DIR,  # Use separate profile directory
            executable_path=CHROME_EXECUTABLE_PATH,  # Use actual Chrome, not Chrome for Testing
            headless=False,
            slow_mo=80,
            timeout=60000,  # 60 second timeout
            args=[
                "--disable-blink-features=AutomationControlled",  # Make it less detectable
                "--disable-dev-shm-usage",  # Overcome limited resource problems
                "--no-first-run",  # Skip first run dialogs
                "--no-default-browser-check",  # Skip default browser check
            ]
        )
        print("✅ Chrome launched successfully\n", flush=True)
        time.sleep(2)  # Give Chrome a moment to fully initialize
    except Exception as e:
        error_msg = str(e)
        if "ProcessSingleton" in error_msg or "profile is already in use" in error_msg:
            print("\n❌ ERROR: Chrome profile is locked!")
            print("   This usually means:")
            print("   1. Chrome is still running (check Activity Monitor)")
            print("   2. A Chrome process crashed and left a lock file")
            print("\n   Try:")
            print("   - Close ALL Chrome windows")
            print("   - Check Activity Monitor for 'Google Chrome' processes")
            print("   - Restart your computer if the problem persists")
            exit(1)
        elif "quit unexpectedly" in error_msg.lower() or "crashed" in error_msg.lower():
            print("\n❌ ERROR: Chrome crashed on launch!")
            print("   This might be due to:")
            print("   1. Profile corruption")
            print("   2. Incompatible extensions")
            print("   3. Chrome version mismatch")
            print("\n   Try:")
            print("   - Close ALL Chrome windows completely")
            print("   - Wait a few seconds and try again")
            print("   - If it persists, try creating a new Chrome profile")
            exit(1)
        else:
            print(f"\n❌ ERROR: {error_msg}")
            raise

    # Get all pages (tabs) - there might already be one open
    pages = context.pages
    if pages:
        page = pages[0]  # Use the first page/tab
        print("✅ Using existing page/tab", flush=True)
    else:
        page = context.new_page()  # Create new page if none exists
        page.goto("about:blank")
        print("✅ Created new page", flush=True)
    
    # Make sure all output is visible
    sys.stdout.flush()
    
    print("\n" + "="*60, flush=True)
    print("✅ Chrome launched successfully!", flush=True)
    print("="*60, flush=True)
    print("\n📋 Instructions:", flush=True)
    print("   1. Look at the Chrome window that just opened", flush=True)
    print("   2. Navigate to the search page in that Chrome window", flush=True)
    print("   3. Perform your search", flush=True)
    print("   4. Wait for the results page with table data to load", flush=True)
    print("   5. ⬇️  COME BACK TO THIS TERMINAL WINDOW ⬇️", flush=True)
    print("   6. Press ENTER here in the terminal to scrape the table\n", flush=True)
    print("   👉 You need to press ENTER in THIS terminal window, not in Chrome!\n", flush=True)
    sys.stdout.flush()
    
    print("\n" + "🔴"*30, flush=True)
    print("⏸️  WAITING FOR YOU TO PRESS ENTER...", flush=True)
    print("🔴"*30 + "\n", flush=True)
    sys.stdout.flush()
    
    user_input = input("➡ Press ENTER in this terminal when you're on the results page with the table...")
    
    print("\n" + "="*60, flush=True)
    print("✅ ENTER PRESSED! Starting to look for table...", flush=True)
    print("="*60 + "\n", flush=True)
    
    # Get the currently active page (user might have navigated in a different tab)
    pages = context.pages
    if len(pages) > 1:
        # If multiple tabs, try to find the one with a table
        print(f"\n📑 Found {len(pages)} tabs. Checking each for table data...")
        page_with_table = None
        for i, p in enumerate(pages):
            try:
                current_url = p.url
                print(f"   Tab {i+1}: {current_url[:80]}...")
                # Quick check if table exists (non-blocking)
                if p.locator("table").count() > 0:
                    page_with_table = p
                    print(f"   ✅ Found table in Tab {i+1}!")
                    break
            except Exception:
                continue
        
        if page_with_table:
            page = page_with_table
        else:
            # Use the last active page (most likely where user navigated)
            page = pages[-1]
            print(f"   Using the most recent tab: {page.url[:80]}...")
    else:
        page = pages[0]
        print(f"\n📍 Current page URL: {page.url[:80]}...")
    
    print("⏳ Waiting for table to load...", flush=True)
    print(f"   Checking page: {page.url}\n", flush=True)
    
    # Wait for table to appear (with retries)
    max_retries = 15
    table_found = False
    for attempt in range(max_retries):
        try:
            # Check if table exists
            table_count = page.locator("table").count()
            print(f"   Attempt {attempt + 1}/{max_retries}: Found {table_count} table(s)", flush=True)
            
            if table_count > 0:
                print(f"   ✅ Found {table_count} table(s)!", flush=True)
                table_found = True
                break
            else:
                if attempt < max_retries - 1:
                    time.sleep(1)
        except Exception as e:
            print(f"   ⚠️  Error on attempt {attempt + 1}: {e}", flush=True)
            if attempt < max_retries - 1:
                time.sleep(1)
    
    if not table_found:
        print(f"\n❌ Could not find a table on the current page: {page.url}")
        print("   Make sure:")
        print("   - You're on the results page with the table visible")
        print("   - The table has loaded completely")
        print("   - You're in the correct tab")
    
    if not table_found:
        print("\n❌ Could not find a table on the current page.")
        print("   Please navigate to the results page and try again.")
        input("\nPress ENTER to close browser...")
        context.close()
        exit(1)
    
    print("✅ Table found!")
    
    # ---- SAFETY CHECK ----
    if captcha_present(page):
        print("\n🧩 CAPTCHA detected!")
        input("   Solve it manually, then press ENTER to continue...")
    
    # ---- MAIN SCRAPING LOOP ----
    print("\n" + "="*60)
    print("🚀 Starting automated scraping...")
    print("="*60 + "\n")
    
    page_num = 1
    all_case_links = []
    max_pages = 10  # Limit pages to prevent infinite loops
    
    while page_num <= max_pages:
        print(f"\n📄 Processing Page {page_num}...")
        print("-" * 60)
        
        # Wait for table to be ready
        try:
            page.wait_for_selector("table.NewSearchResults", timeout=10000)
        except Exception:
            print(f"   ⚠️  Table not found on page {page_num}, stopping...")
            break
        
        # Scrape current page
        csv_data, case_links = scrape_nyscef_table_to_csv(page, page_num)
        
        if case_links:
            all_case_links.extend(case_links)
            print(f"   🔗 Found {len(case_links)} case links on this page")
        
        # Check for next page
        next_page_url = get_next_page_link(page)
        
        if next_page_url and page_num < max_pages:
            print(f"\n   ➡️  Moving to next page...")
            try:
                page.goto(next_page_url, timeout=30000)
                page.wait_for_load_state("networkidle", timeout=30000)
                time.sleep(2)  # Brief pause for page to stabilize
                page_num += 1
            except Exception as e:
                print(f"   ⚠️  Error navigating to next page: {e}")
                break
        else:
            print(f"\n   ✅ Reached last page or max pages limit")
            break
    
    print("\n" + "="*60)
    print(f"✅ Scraping complete! Processed {page_num} page(s)")
    print(f"📊 Total case links found: {len(all_case_links)}")
    print("="*60)
    
    # Ask user if they want to open case links
    if all_case_links:
        print(f"\n🔗 Found {len(all_case_links)} case links")
        response = input("   Do you want to open all case links in new tabs? (y/n, default: n): ").strip().lower()
        
        if response == 'y':
            max_tabs = 20  # Limit to prevent too many tabs
            click_case_links(context, all_case_links, max_tabs=max_tabs)
            print(f"\n   ✅ Opened case links in new tabs")
        else:
            print(f"\n   ⏭️  Skipping link opening")
    
    print("\n" + "="*60)
    print(f"💾 CSV files saved in: {OUTPUT_DIR}/")
    print(f"📁 Files created:")
    for i in range(1, page_num + 1):
        csv_file = os.path.join(OUTPUT_DIR, f"page_{i}.csv")
        if os.path.exists(csv_file):
            print(f"   - {csv_file}")
    
    input("\n🔎 Press ENTER to close browser...")
    context.close()
