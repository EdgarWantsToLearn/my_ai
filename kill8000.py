import os
import subprocess

try:
    out = subprocess.check_output("netstat -ano | findstr 0.0.0.0:8000", shell=True).decode()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5:
            pid = parts[-1]
            if pid != "0":
                print(f"Killing PID {pid}")
                os.system(f"taskkill /F /T /PID {pid}")
except subprocess.CalledProcessError:
    print("Port not in use")
