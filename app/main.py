from fastapi import FastAPI

from app.routers.application import router as application_router

app = FastAPI()
app.include_router(application_router)


@app.get("/")
def read_root():
    return {"message": "Hello, FastAPI!"}


@app.get("/health")
def health_check():
    return {"status": "ok"}
