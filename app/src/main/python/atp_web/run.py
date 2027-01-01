import os
import uvicorn

def main():
    uvicorn.run("atp_web.app:app", host=os.getenv("ATP_WEB_HOST","127.0.0.1"), port=int(os.getenv("ATP_WEB_PORT","8000")), workers=1)

if __name__ == "__main__": main()
