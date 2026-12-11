# Runtime secrets (local only)

Everything in this folder except this file is ignored by Git and excluded from the Docker build
context. Create the two files compose.yaml mounts at run time:

    secrets/script.env   from config/script.env.example
    secrets/agent.env    from config/agent.env.example

For environment smoke tests they can stay as the unfilled templates: the smoke tests read no
credentials. Restrict access to this folder to your own user account.
