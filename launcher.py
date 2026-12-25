"""Root-owned entrypoint, executed by the unprivileged ICS Hub service user."""
from icshub.update import launch

if __name__ == "__main__":
    launch()
