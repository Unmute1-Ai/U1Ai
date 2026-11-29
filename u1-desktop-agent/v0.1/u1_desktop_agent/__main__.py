import uvicorn

if __name__ == "__main__":
    uvicorn.run("u1_desktop_agent.app:app", host="127.0.0.1", port=8765, reload=False, access_log=False)
