import asyncio
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import bearer_scheme, get_current_admin_user
from app.api.dependencies.pagination import PaginationParams, get_pagination
from app.api.write_operations import write_response
from app.db.session import get_db_session
from app.models.content import (
    About,
    Blog,
    Certificate,
    Education,
    Experience,
    Project,
    Service,
    Skill,
    Testimonial,
)
from app.models.user import User
from app.repositories.content import get_visible_record, list_visible_records
from app.repositories.crud import (
    create_record,
    delete_record,
    get_record,
    list_records,
    update_record,
)
from app.schemas.content import (
    AboutCreate,
    AboutResponse,
    BlogCreate,
    BlogResponse,
    BlogUpdate,
    CertificateCreate,
    CertificateResponse,
    CertificateUpdate,
    EducationCreate,
    EducationResponse,
    EducationUpdate,
    ExperienceCreate,
    ExperienceResponse,
    ExperienceUpdate,
    ProjectCreate,
    ProjectResponse,
    ProjectUpdate,
    ServiceCreate,
    ServiceResponse,
    ServiceUpdate,
    SkillCreate,
    SkillResponse,
    SkillUpdate,
    TestimonialCreate,
    TestimonialResponse,
    TestimonialUpdate,
    update_payload,
)
from app.schemas.pagination import PageResponse, paginated_response
from app.services.resume_pdf import fetch_google_drive_pdf, google_drive_file_id

router = APIRouter(tags=["content"])
logger = logging.getLogger(__name__)

SessionDep = Annotated[AsyncSession, Depends(get_db_session)]
AdminDep = Annotated[User, Depends(get_current_admin_user)]
PaginationDep = Annotated[PaginationParams, Depends(get_pagination)]


async def can_view_drafts(
    response: Response,
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> bool:
    # The portfolio and CMS use the same URLs. Never cache a draft or stale publication state.
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Authorization"
    if credentials is None:
        return False
    await get_current_admin_user(credentials, session)
    return True


DraftAccess = Annotated[bool, Depends(can_view_drafts)]
# FastAPI adds the bearer requirement. Document anonymous reads as an alternative.
OPTIONAL_AUTH = {"security": [{}]}


def not_found(resource: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"{resource} was not found.",
    )


async def get_about_record(session: AsyncSession) -> About | None:
    result = await session.execute(select(About).order_by(About.id).limit(2))
    records = list(result.scalars().all())
    if len(records) > 1:
        logger.error("About singleton integrity violation: multiple records exist.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="About content is unavailable because of a data-integrity issue.",
        )
    return records[0] if records else None


@router.get("/about", response_model=AboutResponse | None)
async def get_about(session: SessionDep) -> About | None:
    return await get_about_record(session)


@router.get("/about/resume.pdf", response_class=Response)
async def get_about_resume_pdf(session: SessionDep, download: bool = Query(default=False)) -> Response:
    """Serve the configured public Drive resume as actual PDF bytes for PDF.js."""
    about = await get_about_record(session)
    file_id = google_drive_file_id(about.resume_url) if about and about.resume_url else None
    if file_id is None:
        raise HTTPException(status_code=404, detail="Resume PDF is unavailable.")
    try:
        data = await asyncio.to_thread(fetch_google_drive_pdf, file_id)
    except ValueError:
        raise HTTPException(status_code=503, detail="Resume PDF is temporarily unavailable.") from None
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{"attachment" if download else "inline"}; filename="resume.pdf"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Access-Control-Expose-Headers": "Content-Length",
        },
    )


@router.put("/about", response_model=AboutResponse)
async def upsert_about(
    payload: AboutCreate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    record = await get_about_record(session)
    data = update_payload(payload)
    if record is not None:
        return await write_response(
            update_record(session, record, data), session, "About", response_model=AboutResponse
        )
    return await write_response(
        create_record(session, About, data),
        session,
        "About",
        response_model=AboutResponse,
    )


@router.get("/skills", response_model=PageResponse[SkillResponse])
async def list_skills(session: SessionDep, pagination: PaginationDep) -> dict[str, Any]:
    items, total = await list_records(
        session,
        Skill,
        order_by=Skill.display_order,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return paginated_response(items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.get("/skills/{skill_id}", response_model=SkillResponse)
async def get_skill(skill_id: int, session: SessionDep) -> Skill:
    skill = await get_record(session, Skill, skill_id)
    if skill is None:
        raise not_found("Skill")
    return skill


@router.post("/skills", response_model=SkillResponse, status_code=status.HTTP_201_CREATED)
async def create_skill(
    payload: SkillCreate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    return await write_response(
        create_record(session, Skill, payload.model_dump()),
        session,
        "Skill",
        response_model=SkillResponse,
        status_code=status.HTTP_201_CREATED,
    )


@router.put("/skills/{skill_id}", response_model=SkillResponse)
async def update_skill(
    skill_id: int,
    payload: SkillUpdate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    skill = await get_record(session, Skill, skill_id)
    if skill is None:
        raise not_found("Skill")
    return await write_response(
        update_record(session, skill, update_payload(payload)),
        session,
        "Skill",
        response_model=SkillResponse,
    )


@router.delete("/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_skill(
    skill_id: int,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    skill = await get_record(session, Skill, skill_id)
    if skill is None:
        raise not_found("Skill")
    return await write_response(
        delete_record(session, skill), session, "Skill", status_code=status.HTTP_204_NO_CONTENT
    )


@router.get("/projects", response_model=PageResponse[ProjectResponse], openapi_extra=OPTIONAL_AUTH)
async def list_projects(session: SessionDep, drafts: DraftAccess, pagination: PaginationDep) -> dict[str, Any]:
    items, total = await list_visible_records(
        session,
        Project,
        order_by=Project.display_order,
        include_drafts=drafts,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return paginated_response(items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.get("/projects/{project_id}", response_model=ProjectResponse, openapi_extra=OPTIONAL_AUTH)
async def get_project(project_id: int, session: SessionDep, drafts: DraftAccess) -> Project:
    project = await get_visible_record(session, Project, project_id, include_drafts=drafts)
    if project is None:
        raise not_found("Project")
    return project


@router.post("/projects", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    return await write_response(
        create_record(session, Project, payload.model_dump()),
        session,
        "Project",
        response_model=ProjectResponse,
        status_code=status.HTTP_201_CREATED,
    )


@router.put("/projects/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: int,
    payload: ProjectUpdate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    project = await get_record(session, Project, project_id)
    if project is None:
        raise not_found("Project")
    return await write_response(
        update_record(session, project, update_payload(payload)),
        session,
        "Project",
        response_model=ProjectResponse,
    )


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: int,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    project = await get_record(session, Project, project_id)
    if project is None:
        raise not_found("Project")
    return await write_response(
        delete_record(session, project), session, "Project", status_code=status.HTTP_204_NO_CONTENT
    )


@router.get("/blogs", response_model=PageResponse[BlogResponse], openapi_extra=OPTIONAL_AUTH)
async def list_blogs(session: SessionDep, drafts: DraftAccess, pagination: PaginationDep) -> dict[str, Any]:
    items, total = await list_visible_records(
        session,
        Blog,
        order_by=Blog.created_at.desc(),
        include_drafts=drafts,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return paginated_response(items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.get("/blogs/{blog_id}", response_model=BlogResponse, openapi_extra=OPTIONAL_AUTH)
async def get_blog(blog_id: int, session: SessionDep, drafts: DraftAccess) -> Blog:
    blog = await get_visible_record(session, Blog, blog_id, include_drafts=drafts)
    if blog is None:
        raise not_found("Blog")
    return blog


@router.post("/blogs", response_model=BlogResponse, status_code=status.HTTP_201_CREATED)
async def create_blog(
    payload: BlogCreate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    return await write_response(
        create_record(session, Blog, payload.model_dump()),
        session,
        "Blog",
        response_model=BlogResponse,
        status_code=status.HTTP_201_CREATED,
    )


@router.put("/blogs/{blog_id}", response_model=BlogResponse)
async def update_blog(
    blog_id: int,
    payload: BlogUpdate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    blog = await get_record(session, Blog, blog_id)
    if blog is None:
        raise not_found("Blog")
    return await write_response(
        update_record(session, blog, update_payload(payload)),
        session,
        "Blog",
        response_model=BlogResponse,
    )


@router.delete("/blogs/{blog_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_blog(
    blog_id: int,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    blog = await get_record(session, Blog, blog_id)
    if blog is None:
        raise not_found("Blog")
    return await write_response(
        delete_record(session, blog), session, "Blog", status_code=status.HTTP_204_NO_CONTENT
    )


@router.get("/experience", response_model=PageResponse[ExperienceResponse])
async def list_experience(session: SessionDep, pagination: PaginationDep) -> dict[str, Any]:
    items, total = await list_records(
        session,
        Experience,
        order_by=Experience.display_order,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return paginated_response(items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.get("/experience/{experience_id}", response_model=ExperienceResponse)
async def get_experience(experience_id: int, session: SessionDep) -> Experience:
    experience = await get_record(session, Experience, experience_id)
    if experience is None:
        raise not_found("Experience")
    return experience


@router.post("/experience", response_model=ExperienceResponse, status_code=status.HTTP_201_CREATED)
async def create_experience(
    payload: ExperienceCreate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    return await write_response(
        create_record(session, Experience, payload.model_dump()),
        session,
        "Experience",
        response_model=ExperienceResponse,
        status_code=status.HTTP_201_CREATED,
    )


@router.put("/experience/{experience_id}", response_model=ExperienceResponse)
async def update_experience(
    experience_id: int,
    payload: ExperienceUpdate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    experience = await get_record(session, Experience, experience_id)
    if experience is None:
        raise not_found("Experience")
    return await write_response(
        update_record(session, experience, update_payload(payload)),
        session,
        "Experience",
        response_model=ExperienceResponse,
    )


@router.delete("/experience/{experience_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_experience(
    experience_id: int,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    experience = await get_record(session, Experience, experience_id)
    if experience is None:
        raise not_found("Experience")
    return await write_response(
        delete_record(session, experience),
        session,
        "Experience",
        status_code=status.HTTP_204_NO_CONTENT,
    )


@router.get("/education", response_model=PageResponse[EducationResponse])
async def list_education(session: SessionDep, pagination: PaginationDep) -> dict[str, Any]:
    items, total = await list_records(
        session,
        Education,
        order_by=Education.display_order,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return paginated_response(items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.get("/education/{education_id}", response_model=EducationResponse)
async def get_education(education_id: int, session: SessionDep) -> Education:
    education = await get_record(session, Education, education_id)
    if education is None:
        raise not_found("Education")
    return education


@router.post("/education", response_model=EducationResponse, status_code=status.HTTP_201_CREATED)
async def create_education(
    payload: EducationCreate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    return await write_response(
        create_record(session, Education, payload.model_dump()),
        session,
        "Education",
        response_model=EducationResponse,
        status_code=status.HTTP_201_CREATED,
    )


@router.put("/education/{education_id}", response_model=EducationResponse)
async def update_education(
    education_id: int,
    payload: EducationUpdate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    education = await get_record(session, Education, education_id)
    if education is None:
        raise not_found("Education")
    return await write_response(
        update_record(session, education, update_payload(payload)),
        session,
        "Education",
        response_model=EducationResponse,
    )


@router.delete("/education/{education_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_education(
    education_id: int,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    education = await get_record(session, Education, education_id)
    if education is None:
        raise not_found("Education")
    return await write_response(
        delete_record(session, education),
        session,
        "Education",
        status_code=status.HTTP_204_NO_CONTENT,
    )


@router.get("/certificates", response_model=PageResponse[CertificateResponse], openapi_extra=OPTIONAL_AUTH)
async def list_certificates(session: SessionDep, drafts: DraftAccess, pagination: PaginationDep) -> dict[str, Any]:
    items, total = await list_visible_records(
        session,
        Certificate,
        order_by=Certificate.display_order,
        include_drafts=drafts,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return paginated_response(items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.get(
    "/certificates/{certificate_id}",
    response_model=CertificateResponse,
    openapi_extra=OPTIONAL_AUTH,
)
async def get_certificate(
    certificate_id: int, session: SessionDep, drafts: DraftAccess
) -> Certificate:
    certificate = await get_visible_record(
        session, Certificate, certificate_id, include_drafts=drafts
    )
    if certificate is None:
        raise not_found("Certificate")
    return certificate


@router.post("/certificates", response_model=CertificateResponse, status_code=status.HTTP_201_CREATED)
async def create_certificate(
    payload: CertificateCreate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    return await write_response(
        create_record(session, Certificate, payload.model_dump()),
        session,
        "Certificate",
        response_model=CertificateResponse,
        status_code=status.HTTP_201_CREATED,
    )


@router.put("/certificates/{certificate_id}", response_model=CertificateResponse)
async def update_certificate(
    certificate_id: int,
    payload: CertificateUpdate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    certificate = await get_record(session, Certificate, certificate_id)
    if certificate is None:
        raise not_found("Certificate")
    return await write_response(
        update_record(session, certificate, update_payload(payload)),
        session,
        "Certificate",
        response_model=CertificateResponse,
    )


@router.delete("/certificates/{certificate_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_certificate(
    certificate_id: int,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    certificate = await get_record(session, Certificate, certificate_id)
    if certificate is None:
        raise not_found("Certificate")
    return await write_response(
        delete_record(session, certificate),
        session,
        "Certificate",
        status_code=status.HTTP_204_NO_CONTENT,
    )


@router.get("/testimonials", response_model=PageResponse[TestimonialResponse], openapi_extra=OPTIONAL_AUTH)
async def list_testimonials(session: SessionDep, drafts: DraftAccess, pagination: PaginationDep) -> dict[str, Any]:
    items, total = await list_visible_records(
        session,
        Testimonial,
        order_by=Testimonial.display_order,
        include_drafts=drafts,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return paginated_response(items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.get(
    "/testimonials/{testimonial_id}",
    response_model=TestimonialResponse,
    openapi_extra=OPTIONAL_AUTH,
)
async def get_testimonial(
    testimonial_id: int, session: SessionDep, drafts: DraftAccess
) -> Testimonial:
    testimonial = await get_visible_record(
        session, Testimonial, testimonial_id, include_drafts=drafts
    )
    if testimonial is None:
        raise not_found("Testimonial")
    return testimonial


@router.post(
    "/testimonials",
    response_model=TestimonialResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_testimonial(
    payload: TestimonialCreate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    return await write_response(
        create_record(session, Testimonial, payload.model_dump()),
        session,
        "Testimonial",
        response_model=TestimonialResponse,
        status_code=status.HTTP_201_CREATED,
    )


@router.put("/testimonials/{testimonial_id}", response_model=TestimonialResponse)
async def update_testimonial(
    testimonial_id: int,
    payload: TestimonialUpdate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    testimonial = await get_record(session, Testimonial, testimonial_id)
    if testimonial is None:
        raise not_found("Testimonial")
    return await write_response(
        update_record(session, testimonial, update_payload(payload)),
        session,
        "Testimonial",
        response_model=TestimonialResponse,
    )


@router.delete("/testimonials/{testimonial_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_testimonial(
    testimonial_id: int,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    testimonial = await get_record(session, Testimonial, testimonial_id)
    if testimonial is None:
        raise not_found("Testimonial")
    return await write_response(
        delete_record(session, testimonial),
        session,
        "Testimonial",
        status_code=status.HTTP_204_NO_CONTENT,
    )


@router.get("/services", response_model=PageResponse[ServiceResponse], openapi_extra=OPTIONAL_AUTH)
async def list_services(session: SessionDep, drafts: DraftAccess, pagination: PaginationDep) -> dict[str, Any]:
    items, total = await list_visible_records(
        session,
        Service,
        order_by=Service.display_order,
        include_drafts=drafts,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return paginated_response(items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.get("/services/{service_id}", response_model=ServiceResponse, openapi_extra=OPTIONAL_AUTH)
async def get_service(service_id: int, session: SessionDep, drafts: DraftAccess) -> Service:
    service = await get_visible_record(session, Service, service_id, include_drafts=drafts)
    if service is None:
        raise not_found("Service")
    return service


@router.post("/services", response_model=ServiceResponse, status_code=status.HTTP_201_CREATED)
async def create_service(
    payload: ServiceCreate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    return await write_response(
        create_record(session, Service, payload.model_dump()),
        session,
        "Service",
        response_model=ServiceResponse,
        status_code=status.HTTP_201_CREATED,
    )


@router.put("/services/{service_id}", response_model=ServiceResponse)
async def update_service(
    service_id: int,
    payload: ServiceUpdate,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    service = await get_record(session, Service, service_id)
    if service is None:
        raise not_found("Service")
    return await write_response(
        update_record(session, service, update_payload(payload)),
        session,
        "Service",
        response_model=ServiceResponse,
    )


@router.delete("/services/{service_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_service(
    service_id: int,
    session: SessionDep,
    _current_user: AdminDep,
) -> Response:
    service = await get_record(session, Service, service_id)
    if service is None:
        raise not_found("Service")
    return await write_response(
        delete_record(session, service), session, "Service", status_code=status.HTTP_204_NO_CONTENT
    )
