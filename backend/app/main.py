import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.cases import router as cases_router
from app.api.health import router as health_router
from app.api.investigations import router as investigations_router
from app.config import get_settings

# 앱 로그 형식
APP_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


# 앱 로거 설정
# uvicorn이 설정하지 않는 app 로거에 처리기가 없을 때만 stderr 처리기를 붙이는 함수
def configure_app_logging() -> None:
    # app 아래 모든 모듈 로거의 부모
    app_logger = logging.getLogger("app")
    # 이미 처리기가 있으면 그대로 둠 (중복 출력 방지)
    if app_logger.handlers:
        return
    # stderr로 시각·수준·로거 이름과 함께 출력
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(APP_LOG_FORMAT))
    app_logger.addHandler(handler)
    # INFO 이상 기록 (상위 로거 전달은 유지해 테스트에서도 받을 수 있게 함)
    app_logger.setLevel(logging.INFO)


# 요청 검증 오류 응답
# 요청 본문·인자 검증 실패를 {"detail": {"code", "message"}} 형식의 422 응답으로 바꾸는 함수
async def handle_validation_error(
    request: Request, error: RequestValidationError
) -> JSONResponse:
    # 오류마다 "위치: 원인" 요약
    parts = []
    for item in error.errors():
        location = ".".join(str(part) for part in item.get("loc", ()))
        parts.append(f"{location}: {item.get('msg', '')}")
    # 정해진 형식으로 응답
    message = "요청 형식이 올바르지 않습니다: " + "; ".join(parts)
    return JSONResponse(
        status_code=422,
        content={"detail": {"code": "invalid_request", "message": message}},
    )


# 앱 생성
# 설정을 읽어 CORS·라우터·검증 오류 응답을 등록한 FastAPI 앱을 만드는 함수
def create_app() -> FastAPI:
    # app 로거 설정 (uvicorn 로그와 함께 보이게)
    configure_app_logging()
    # 환경변수 설정 로드
    settings = get_settings()
    # FastAPI 앱 생성
    app = FastAPI(title="Cluvelle API")
    # 설정된 Origin만 허용하는 CORS 등록 (와일드카드 사용 안 함, SSE 이어 받기 헤더 허용)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Last-Event-ID"],
    )
    # 요청 검증 오류를 정해진 형식으로 응답
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    # 헬스 체크·사건·수사 라우터 등록
    app.include_router(health_router)
    app.include_router(cases_router)
    app.include_router(investigations_router)
    # 완성된 앱 반환
    return app


# uvicorn이 불러갈 앱 인스턴스
app = create_app()
