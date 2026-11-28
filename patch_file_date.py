import os
import re

files = [
    '/home/local-ai/Desktop/vultr/v14_multislot_engine.py',
    '/home/local-ai/Desktop/vultr/updates/v14_multislot_engine_nextgen.py'
]

for f_path in files:
    with open(f_path, 'r') as f:
        content = f.read()

    # 1. Add file date helper into __init__
    old_init = """        self.total_realized_pnl = 0.0  # Cumulative Realized PnL ($)
        self.total_closed_trades = 0
        self.total_win_trades = 0
        self.last_dash_time = 0.0"""

    new_init = """        self.total_realized_pnl = 0.0  # Cumulative Realized PnL ($)
        self.total_closed_trades = 0
        self.total_win_trades = 0
        self.last_dash_time = 0.0
        # Engine build / file modification timestamp
        try:
            self.file_path = os.path.abspath(__file__)
            mtime = os.path.getmtime(self.file_path)
            self.file_date_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))
            self.file_basename = os.path.basename(self.file_path)
        except Exception:
            self.file_date_str = "Unknown"
            self.file_basename = "v14_engine.py" """

    if old_init in content:
        content = content.replace(old_init, new_init)
        print(f"Added file date property to __init__ in {f_path}")

    # 2. Add File Build Date directly to the dashboard header
    old_dash_header = 'dash_logger.info(f"=== [MULTI-SLOT BUDGET DASHBOARD] {time.strftime(\'%Y-%m-%d %H:%M:%S\')} ===")'
    new_dash_header = 'dash_logger.info(f"=== [MULTI-SLOT BUDGET DASHBOARD] {time.strftime(\'%Y-%m-%d %H:%M:%S\')} | Build Date: {self.file_date_str} ({self.file_basename}) ===")'

    if old_dash_header in content:
        content = content.replace(old_dash_header, new_dash_header)
        print(f"Added file date display to dashboard in {f_path}")

    with open(f_path, 'w') as f:
        f.write(content)

print("Both engines updated with file date monitoring successfully!")
