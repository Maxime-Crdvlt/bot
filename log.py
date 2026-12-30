from datetime import datetime

def log(message):
    heure = datetime.now().strftime("%H:%M:%S")
    print(f"[{heure}] {message}", flush=True)