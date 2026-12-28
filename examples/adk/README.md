# Chat with the server in ADK web

This is an agent built with Google's Agent Development Kit. It calls this server's tools as the person using the page. Gemini runs through your own gcloud login, so you need a Google Cloud project with the Vertex AI API enabled.

1. Start the MCP server and leave it running.

2. Copy `examples/adk/.env.example` to `examples/adk/.env`. Fill in your Google Cloud project, the tenant ID and both app IDs.

3. Log in to Google for Gemini. You only need to do this once.

   ```bash
   gcloud auth application-default login
   ```

4. In another terminal, start the page from this project's main folder, the same one you start the server from. Then open `http://localhost:8001`.

   ```bash
   uv run --directory examples/adk web.py
   ```

Opening the page signs you in through Entra single sign-on. If the browser is already signed in to Microsoft with one account, nothing is asked. If it knows several accounts, Microsoft asks which one to use. To compare two users, open the page in two browser profiles.

`web.py` runs the normal ADK web page with a sign-in in front of it, because `adk web` has no login of its own. The agent acts as whoever is signed in to the browser, and people can't open each other's chats. Start it with `web.py` and not `adk web`, or the agent will answer that you're not signed in.

To talk to the server on Cloud Run instead, set `MCP_SERVER_URL` to its address and restart the page. If the Cloud Run service is private, also set `CLOUD_RUN_PRIVATE=true`. The page then adds your own gcloud login in the `X-Serverless-Authorization` header, which Cloud Run checks, and the Entra token stays in `Authorization` for the server.

Sign-ins stay in memory. After a restart, reload the page to sign in again. ADK saves your chats, including what the tools returned, in `examples/adk/entra_agent/.adk/`.

This is still a demo for your own machine. ADK's page also has developer tools, such as traces, evaluations and deployment, that every signed-in person can use. To host an agent for other people, put your own web app in front of it, and register that app in Entra under the **Web** platform with its `https` address.
