# Docker Startup Issues - Manual Fix

## Problem
Docker daemon socket not responding even though Docker Desktop is running.

## Solution

### Step 1: Force Quit Docker Desktop
1. Press `Cmd + Option + Esc` (or use Activity Monitor)
2. Select "Docker Desktop"
3. Click "Force Quit"

### Step 2: Restart Docker Desktop
1. Click Applications in Finder
2. Double-click Docker.app to launch it
3. You'll see the Docker icon appear in the menu bar
4. Wait 30-60 seconds for it to fully start (watch the menu bar icon)

### Step 3: Verify Docker is Running
```bash
docker ps
```

Should see something like:
```
CONTAINER ID   IMAGE     COMMAND   CREATED   STATUS    PORTS     NAMES
```

### Step 4: Start Moondream Container

Once Docker is verified working, run:

```bash
cd /path/to/PromptChain-api
docker-compose up -d moondream-vision
```

Watch for:
```
✅ Container moondream-vision created
✅ Container moondream-vision started
```

### Step 5: Wait for Model to Load

```bash
docker logs -f moondream-vision
```

Watch for:
```
INFO:__main__:Moondream 2B model loaded successfully
```

Then `Ctrl+C` to exit logs.

### Step 6: Verify Health

```bash
curl http://localhost:8001/health
```

Should return:
```json
{
  "status": "healthy",
  "model_loaded": true,
  "device": "cuda:0" or "cpu"
}
```

### Step 7: Start Backend

```bash
npm run start:dev
```

## If Still Not Working

### Check Docker Desktop Logs
1. Click Docker icon in menu bar
2. Select "Troubleshoot"
3. Look for error messages

### Reset Docker (Last Resort)
1. Docker menu → Preferences → Reset
2. Choose "Reset Docker to factory defaults"
3. Restart your Mac

### Alternative: Use Colima (Open Source Docker)
If Docker Desktop continues to fail:

```bash
# Install Colima
brew install colima

# Start Colima
colima start

# Now Docker should work with colima instead
docker ps
```

## Contact Support
If issues persist, check:
- Docker Desktop system requirements for macOS
- Available disk space (need ~5GB for Moondream)
- RAM available (need ~4-6GB)
