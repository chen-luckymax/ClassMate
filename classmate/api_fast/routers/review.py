"""Review space routes: overview, spaced-repetition attempts and note quiz."""

from __future__ import annotations

from fastapi import FastAPI

from ..http import PROTECTED_RESPONSES
from ..schemas import (
    QuizGradeOut,
    QuizGradeRequest,
    QuizOut,
    QuizRequest,
    ReviewAttemptOut,
    ReviewAttemptRequest,
    ReviewFlagRequest,
    ReviewItemOut,
    ReviewMasteredRequest,
    ReviewOverviewOut,
)
from ...review import ReviewService, grade_quiz, quiz_for


def register_review_routes(app: FastAPI, resolve_runtime) -> None:
    def service() -> tuple[ReviewService, object, object]:
        active_settings, active_db, _ = resolve_runtime()
        return ReviewService(active_db, active_settings), active_settings, active_db

    @app.get("/api/v1/review", response_model=ReviewOverviewOut, responses=PROTECTED_RESPONSES)
    @app.get("/api/v1/review/overview", response_model=ReviewOverviewOut, responses=PROTECTED_RESPONSES)
    def review_overview():
        review, _, _ = service()
        return review.overview()

    @app.post(
        "/api/v1/review/items/{item_key}/flag",
        response_model=ReviewItemOut,
        responses=PROTECTED_RESPONSES,
    )
    def review_flag(item_key: str, payload: ReviewFlagRequest):
        review, _, _ = service()
        return review.flag(item_key, starred=payload.starred, needs_work=payload.needs_work)

    @app.post(
        "/api/v1/review/items/{item_key}/attempt",
        response_model=ReviewAttemptOut,
        responses=PROTECTED_RESPONSES,
    )
    def review_attempt(item_key: str, payload: ReviewAttemptRequest):
        review, _, _ = service()
        return review.attempt(item_key, payload.result)

    @app.post(
        "/api/v1/review/items/{item_key}/mastered",
        response_model=ReviewItemOut,
        responses=PROTECTED_RESPONSES,
    )
    def review_mastered(item_key: str, payload: ReviewMasteredRequest):
        review, _, _ = service()
        return review.set_mastered(item_key, payload.mastered)

    @app.post("/api/v1/review/quiz", response_model=QuizOut, responses=PROTECTED_RESPONSES)
    def review_quiz(payload: QuizRequest):
        _, active_settings, active_db = service()
        return quiz_for(active_settings, active_db, payload.run_id)

    @app.post("/api/v1/review/quiz/grade", response_model=QuizGradeOut, responses=PROTECTED_RESPONSES)
    def review_quiz_grade(payload: QuizGradeRequest):
        _, active_settings, active_db = service()
        return grade_quiz(
            active_settings,
            active_db,
            run_id=payload.run_id,
            question_key=payload.question_key,
            selected_index=payload.selected_index,
        )