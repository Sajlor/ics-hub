import os
import uvicorn

if __name__ == "__main__":
    # Single worker: one scheduler, one synchronization lock.
    # No access log: request URLs can contain secret subscription tokens.
    uvicorn.run("icshub.app:create_app", factory=True, workers=1,
                host=os.environ.get("ICS_HUB_HOST", "127.0.0.1"),
                port=int(os.environ.get("ICS_HUB_PORT", "8080")),
                access_log=False)
