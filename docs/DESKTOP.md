# Aura Desktop: what it is and how to open it

Aura Desktop is another view of the same Aura agent you use in the terminal. It opens in your browser, but it is served on your machine by Aura; it is not a separate agent, a second configuration, or a cloud account.

The terminal and Desktop views share the selected Aura profile, model setups, project notebooks, sessions, saved chats, approvals, settings, and history. A chat saved in either view can be resumed from the other with the same chat identity. Model credentials stay in Aura's shared credential store rather than being copied into a separate Desktop store.

Installation and initial setup still belong to the CLI. Install Aura and finish `aura setup` first; the Desktop does not repeat that setup on a separate onboarding screen.

## Open the app

Open a terminal in the project you want to work on, then run:

```sh
cd my-project
aura app
```

Aura starts or reuses its local app server and opens the signed-in Desktop view. To use a profile other than the active one:

```sh
aura -p work app
```

If you need the sign-in address without opening a browser automatically:

```sh
aura app --no-browser
```

Open the printed address only in a browser you trust on that machine. The sign-in code and address are not something to post or share.

The same command is documented for macOS, Linux, WSL, and Windows PowerShell. No second installer or model setup is required for Desktop. If Aura is not installed or configured yet, start with the [README Quick start](../README.md#-quick-start) or the [install guide](simple/GUIDE.md#-install-in-detail).
