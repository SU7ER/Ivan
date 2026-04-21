from pydantic import BaseModel, ConfigDict, Field


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LoginIn(BaseModel):
    login: str
    password: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    login: str
    name: str
    role: str
    email: str
    initials: str
    balance: str
    expense_month: str
    tokens_month: str


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    date: str
    type: str
    source: str
    method: str
    status: str
    tokens: str
    cost: str
    user: str
    owner: str


class TaskCreateIn(BaseModel):
    type: str
    source: str
    method: str = "auto"


class TaskFiltersIn(BaseModel):
    type: str = "all"
    status: str = "all"
    method: str = "all"
    source: str = ""


class ParseRunIn(BaseModel):
    url: str
    method: str = "auto"
    filters: list[str] = Field(default_factory=list)


class ParseResultRowOut(BaseModel):
    n: int
    kind: str = "lead"
    cat: str
    name: str
    inn: str
    rev: str
    site: str


class ParsingDatabaseRowOut(BaseModel):
    n: int
    category: str
    name: str
    inn: str
    site: str
    source: str
    date: str | None = None


class NewsJobCreateIn(BaseModel):
    description: str
    frequency: str
    mode: str = "auto"
    summary_time: str = "09:00"
    filters: list[str] = Field(default_factory=list)


class NewsJobOut(BaseModel):
    id: int
    title: str
    description: str
    frequency: str
    mode: str
    summary_time: str
    filters: list[str]
    last_run_at: str | None = None
    owner: str


class NewsSourceCreateIn(BaseModel):
    url: str
    source_type: str


class NewsSourceOut(BaseModel):
    id: int
    url: str
    source_type: str
    owner: str


class NewsFeedOut(BaseModel):
    id: int
    title: str
    text: str
    source: str
    image: str
    link: str | None = None
    published_at: str | None = None
    created_at: str | None = None


class PasswordChangeIn(BaseModel):
    old_password: str
    new_password: str


class UserProfileOut(BaseModel):
    user: UserOut
    total: int
    running: int
    done: int
    err: int
    tokens_total: int
    spend_total: float
    leads_total: int
    last_tasks: list[TaskOut]


class FinanceSummaryOut(BaseModel):
    balance: str
    expense_total: float
    tokens_total: int


class FinanceRowOut(BaseModel):
    date: str
    type: str
    source: str
    method: str
    tokens: str
    cost: str
    user: str


class ParserSiteOut(BaseModel):
    id: int
    domain: str
    parser_kind: str
    status: str
    is_active: bool
    has_script: bool
    success_runs: int
    fail_runs: int
    notes: str
    last_used_at: str | None
    updated_at: str


class ParserSiteDetailOut(BaseModel):
    id: int
    domain: str
    parser_kind: str
    status: str
    is_active: bool
    script_code: str
    notes: str
    success_runs: int
    fail_runs: int
    last_used_at: str | None
    updated_at: str


class ParserSiteUpsertIn(BaseModel):
    domain: str
    parser_kind: str = "custom_script"
    status: str = "active"
    is_active: bool = True
    script_code: str = ""
    notes: str = ""


class ParserGenerateDraftIn(BaseModel):
    domain: str
    sample_url: str | None = None
    force: bool = False


class HealthOut(BaseModel):
    status: str

