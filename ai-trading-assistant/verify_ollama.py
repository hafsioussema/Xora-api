import requests
import sys

OLLAMA_URL = "http://localhost:11434"
MODEL = "llama3.2:latest"

def check_ollama():
    print(f"Checking Ollama at {OLLAMA_URL}...")
    try:
        # Check if service is running
        resp = requests.get(f"{OLLAMA_URL}/")
        if resp.status_code == 200:
            print("✅ Ollama service is running.")
        else:
            print(f"❌ Ollama service responded with status {resp.status_code}")
            return False

        # Check for model
        print(f"Checking for model: {MODEL}...")
        resp = requests.get(f"{OLLAMA_URL}/api/tags")
        if resp.status_code == 200:
            models = [m['name'] for m in resp.json()['models']]
            if MODEL in models:
                print(f"✅ Model '{MODEL}' found.")
                return True
            else:
                print(f"❌ Model '{MODEL}' NOT found. Available models:")
                for m in models:
                    print(f"  - {m}")
                print(f"\nPlease run: ollama pull {MODEL}")
                return False
        else:
            print(f"❌ Failed to list models: {resp.status_code}")
            return False

    except requests.exceptions.ConnectionError:
        print("❌ Could not connect to Ollama. Is it running?")
        print("Please download and run Ollama from https://ollama.com")
        return False
    except Exception as e:
        print(f"❌ An error occurred: {e}")
        return False

if __name__ == "__main__":
    success = check_ollama()
    sys.exit(0 if success else 1)
