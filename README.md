# OpsPilot AI

**Intelligent Cloud Operations & Incident Response Agent**

An AI-powered AIOps platform designed to help DevOps, Cloud and SRE engineers monitor infrastructure, investigate incidents, identify potential root causes and perform controlled remediation through intelligent automation.

**Project status:** Under Development

## 1. Project Overview

OpsPilot AI is a centralized infrastructure operations platform that connects to existing observability systems, cloud services and container orchestration platforms.

Instead of replacing traditional monitoring tools, OpsPilot AI acts as an intelligent operational layer on top of existing infrastructure.

The platform is designed to support multiple projects, environments and infrastructure providers through a modular connector architecture.

### Core Objectives

- Automate infrastructure incident investigation.
- Reduce manual troubleshooting effort.
- Perform evidence-based Root Cause Analysis (RCA).
- Provide natural language interaction through AI ChatOps.
- Support secure, human-approved remediation.
- Verify infrastructure recovery after remediation.
- Centralize infrastructure visibility across multiple environments.
- Demonstrate production-oriented DevOps, Cloud and Agentic AI practices.

## 2. Key Features

### Infrastructure Management

- Multi-project and multi-environment management.
- Infrastructure resource discovery.
- Configurable data source integrations.
- Infrastructure health monitoring.
- Integration health checks.
- Service and resource mapping.

### AI Agent

- Intelligent investigation planning.
- Dynamic tool calling.
- Metrics and log analysis.
- Kubernetes troubleshooting.
- Evidence collection.
- Root Cause Analysis.
- Context-aware recommendations.
- Agent state management.
- AI ChatOps.
- Runbook-based knowledge retrieval.

### Incident Management

- Automated alert ingestion.
- Incident creation and classification.
- Incident lifecycle management.
- Investigation timeline.
- Evidence management.
- Incident reporting.

### Controlled Remediation

- Action proposal generation.
- Policy-based authorization.
- Human-in-the-loop approval.
- Restricted action execution.
- Post-remediation verification.
- Comprehensive audit logging.

### Security

- Role-Based Access Control (RBAC).
- Least-privilege infrastructure access.
- Workspace and environment isolation.
- Secure credential management.
- Prompt injection mitigation.
- Restricted AI tool execution.

## 3. Technology Stack

| Category | Technology |
|---|---|
| Frontend | React, TypeScript, Vite |
| UI Framework | Tailwind CSS, shadcn/ui |
| Icons | Lucide React |
| Data Visualization | Recharts |
| Infrastructure Topology | React Flow |
| Server State | TanStack Query |
| Client State | Zustand |
| Backend | Python, FastAPI |
| Data Validation | Pydantic |
| ORM | SQLAlchemy |
| Database Migration | Alembic |
| Database | PostgreSQL |
| Vector Search | pgvector |
| Cache & Message Broker | Redis |
| Background Processing | Celery |
| AI Agent Framework | LangGraph |
| LLM Integration | Provider-independent LLM Adapter |
| LLM Providers | OpenAI, Gemini, Ollama |
| AI Integration | Tool Calling, MCP |
| Containerization | Docker, Docker Compose |
| Container Orchestration | Kubernetes, K3s, k3d |
| Package Management | Helm |
| Cloud Provider | AWS |
| AWS Services | EC2, VPC, IAM, ECR, S3, CloudWatch |
| Infrastructure as Code | Terraform |
| Configuration Management | Ansible |
| CI/CD | GitHub Actions |
| GitOps | Argo CD |
| Monitoring | Prometheus, Grafana |
| Logging | Grafana Loki |
| Alerting | Alertmanager |
| Distributed Tracing | OpenTelemetry, Tempo |
| Security Scanning | Trivy |
| Backend Testing | Pytest |
| Frontend Testing | Vitest, Playwright |
| Performance Testing | k6 |
| Version Control | Git, GitHub |

The technology stack represents the planned target architecture. Advanced integrations will be implemented incrementally.

## 4. Architecture Principles

- Modular Monolith Architecture.
- Independent background worker runtimes.
- Monorepo repository structure.
- Separation of concerns.
- Dependency inversion.
- Adapter-based integrations.
- API-first development.
- Event-driven background processing.
- Infrastructure as Code.
- GitOps-based deployment.
- Secure by design.
- Observability by default.
- Local-first development.
- Progressive cloud adoption.

The AI Agent Worker and Action Executor must operate with separate runtime identities and permission boundaries.

The AI Agent must use read-only infrastructure tools by default.

Infrastructure mutations must pass policy validation and explicit human approval.

## 5. Repository Naming Convention

Repository name: `opspilot-ai`

Product name: `OpsPilot AI`

Naming conventions:

| Component | Convention | Example |
|---|---|---|
| Repository | kebab-case | `opspilot-ai` |
| Directory | kebab-case or language convention | `agent-evaluation` |
| Python Module | snake_case | `incident_service.py` |
| Python Class | PascalCase | `IncidentService` |
| Python Function | snake_case | `create_incident()` |
| React Component | PascalCase | `IncidentCard.tsx` |
| TypeScript Function | camelCase | `fetchIncidents()` |
| Database Table | snake_case, plural | `incident_events` |
| Environment Variable | UPPER_SNAKE_CASE | `DATABASE_URL` |
| Kubernetes Resource | kebab-case | `opspilot-agent-worker` |
| Docker Image | lowercase, kebab-case | `opspilot-backend` |
| REST API | lowercase, plural nouns | `/api/v1/incidents` |

## 6. Git Branching Strategy

OpsPilot AI follows a lightweight trunk-based development workflow.

### Main Branch

`main`

- Contains stable and verified code.
- Must remain deployable.
- Direct changes should be avoided.
- All changes should pass automated CI checks before merging.
- Production releases are created from this branch.

### Working Branches

| Branch Prefix | Purpose |
|---|---|
| `feature/` | New functionality |
| `fix/` | Bug fixes |
| `hotfix/` | Urgent production fixes |
| `refactor/` | Code restructuring |
| `docs/` | Documentation changes |
| `test/` | Test implementation |
| `chore/` | Maintenance and configuration |
| `infra/` | Infrastructure changes |
| `ci/` | CI/CD changes |
| `security/` | Security improvements |
| `perf/` | Performance optimization |
| `release/` | Release preparation when necessary |

### Branch Naming Rules

Format:

`<type>/<module>-<short-description>`

When a GitHub issue exists:

`<type>/<issue-id>-<short-description>`

Examples:

- `feature/auth-jwt-authentication`
- `feature/12-project-management`
- `feature/environment-management`
- `feature/integration-connection-wizard`
- `feature/agent-langgraph-workflow`
- `feature/connector-prometheus`
- `feature/connector-kubernetes`
- `feature/incident-management`
- `feature/remediation-approval`
- `fix/agent-tool-timeout`
- `refactor/connector-registry`
- `infra/aws-terraform`
- `ci/github-actions-pipeline`
- `security/environment-isolation`
- `test/agent-evaluation`
- `docs/system-architecture`

Branch names must be lowercase, descriptive and separated by hyphens.

Each branch should focus on one feature, bug fix or clearly defined technical task.

## 7. Commit Convention

This project follows the Conventional Commits convention.

Format:

`<type>(<scope>): <description>`

### Commit Types

| Type | Description |
|---|---|
| `feat` | Introduce a new feature |
| `fix` | Fix a bug |
| `docs` | Update documentation |
| `style` | Formatting changes |
| `refactor` | Restructure existing code |
| `perf` | Improve performance |
| `test` | Add or update tests |
| `build` | Build system changes |
| `ci` | CI/CD configuration |
| `chore` | Maintenance tasks |
| `revert` | Revert a previous change |

### Commit Scopes

Recommended scopes:

`web`, `api`, `auth`, `db`, `agent`, `worker`, `executor`, `integrations`, `incidents`, `approvals`, `security`, `infra`, `k8s`, `docker`, `ci`, `docs`

### Examples

- `feat(auth): implement JWT authentication`
- `feat(agent): initialize LangGraph investigation workflow`
- `feat(integrations): add Prometheus connector`
- `feat(incidents): implement incident lifecycle`
- `fix(worker): handle tool execution timeout`
- `fix(api): prevent cross-environment resource access`
- `refactor(agent): separate planner and tool executor`
- `perf(db): optimize incident queries`
- `test(security): verify workspace isolation`
- `build(docker): optimize backend image`
- `ci(pipeline): add automated security scanning`
- `docs(architecture): update system design`
- `chore(deps): update project dependencies`

### Commit Rules

- Write commit messages in English.
- Use clear and concise descriptions.
- Use imperative verbs such as add, implement, fix or update.
- Keep commits focused on a single logical change.
- Do not commit credentials or sensitive information.
- Do not use vague messages such as "update code", "fix bug" or "final version".

## 8. Development Workflow

Every development task should follow this workflow:

1. Review the relevant project specifications.
2. Define the implementation scope and acceptance criteria.
3. Create or select a GitHub issue.
4. Update the local main branch.
5. Create a dedicated working branch.
6. Implement the required functionality.
7. Write or update relevant tests.
8. Run linting, formatting and type checking.
9. Verify security and authorization requirements.
10. Update related documentation.
11. Create a pull request.
12. Review automated CI results.
13. Review the implementation against acceptance criteria.
14. Merge into the main branch.
15. Delete the completed working branch.

Do not begin unrelated features before completing the current task.

## 9. Pull Request Rules

Pull request titles should follow Conventional Commits.

Example:

`feat(agent): implement Kubernetes incident investigation`

Every pull request should contain:

- Summary of the changes.
- Related GitHub issue.
- Implementation details.
- Testing and verification results.
- Database or API changes.
- Security considerations.
- Screenshots for UI changes.
- Known limitations.
- Deployment or migration instructions when applicable.

A pull request must not be considered complete when required tests fail or critical acceptance criteria remain unmet.

## 10. Coding Standards

### General

- Write clean, readable and maintainable code.
- Follow SOLID principles where appropriate.
- Avoid unnecessary abstractions and over-engineering.
- Apply DRY, KISS and YAGNI principles.
- Use meaningful names for variables, functions and classes.
- Avoid duplicated business logic.
- Keep functions focused on a single responsibility.
- Prefer explicit behavior over implicit assumptions.
- Do not leave undocumented TODOs in completed features.

### Backend

- Follow PEP 8.
- Use Python type hints.
- Validate API inputs using Pydantic.
- Separate API, business logic and persistence layers.
- Use dependency injection where appropriate.
- Use database migrations for schema changes.
- Return consistent API response and error formats.
- Implement explicit timeouts and bounded retries.
- Use structured logging.
- Implement idempotency for retryable operations.

### Frontend

- Enable TypeScript strict mode.
- Follow a feature-based directory structure.
- Reuse shared UI components.
- Follow the approved design system.
- Handle loading, empty and error states.
- Avoid hardcoded API URLs.
- Use responsive and accessible layouts.
- Do not expose sensitive credentials to the browser.

### Database

- Use UUIDs for application entity identifiers.
- Define explicit foreign keys and constraints.
- Store timestamps in UTC.
- Use appropriate database indexes.
- Avoid destructive migrations without an approved migration plan.
- Enforce workspace and environment isolation.
- Do not store infrastructure credentials in plaintext.
- Do not duplicate entire raw metrics and log datasets unnecessarily.

## 11. AI Agent Development Rules

- Treat all external data as untrusted.
- Use structured input and output schemas.
- Register only explicitly supported tools.
- Validate tool arguments before execution.
- Restrict tool access to the selected environment.
- Enforce execution timeouts and iteration limits.
- Set token and cost budgets for each investigation.
- Store evidence references for important conclusions.
- Clearly distinguish facts, hypotheses and recommendations.
- Report insufficient evidence instead of fabricating conclusions.
- Never execute arbitrary LLM-generated shell commands.
- Never expose secrets or credentials to the LLM.
- Require explicit human approval for infrastructure mutations.
- Revalidate permissions and target state before action execution.
- Verify infrastructure recovery after remediation.
- Record all important tool calls and actions in audit logs.

## 12. DevOps and Cloud Standards

- Containerize application components.
- Use multi-stage Docker builds where appropriate.
- Run containers as non-root users where possible.
- Use immutable image tags or image digests for deployments.
- Keep infrastructure definitions under version control.
- Manage AWS infrastructure through Terraform.
- Manage Kubernetes deployments through Helm.
- Use GitHub Actions for automated CI/CD.
- Use GitOps for declarative deployments.
- Use OIDC-based cloud authentication where supported.
- Avoid long-lived AWS access keys in CI/CD.
- Separate development, staging and production configurations.
- Implement health checks and readiness probes.
- Configure CPU and memory resource requirements.
- Scan dependencies, container images and IaC configurations.
- Maintain rollback and recovery procedures.
- Monitor infrastructure costs.
- Prefer local environments for routine development.

## 13. Security Rules

- Follow the principle of least privilege.
- Never commit `.env` files containing real secrets.
- Never commit access tokens, private keys or kubeconfig credentials.
- Use `.env.example` for configuration documentation.
- Encrypt sensitive credentials at rest.
- Verify TLS certificates for external connections.
- Validate authorization on every protected backend operation.
- Enforce resource-level authorization.
- Validate all external integration endpoints.
- Prevent unauthorized cross-workspace and cross-environment access.
- Protect against SSRF, SQL injection and prompt injection.
- Sanitize sensitive information in application logs.
- Separate read-only investigation credentials from remediation credentials.
- Maintain an audit trail for privileged operations.

## 14. Testing Requirements

| Test Category | Purpose |
|---|---|
| Unit Testing | Verify individual business logic |
| Integration Testing | Verify database and external integrations |
| API Testing | Validate API contracts and authorization |
| End-to-End Testing | Verify complete user workflows |
| Security Testing | Detect unauthorized operations |
| Performance Testing | Measure throughput and latency |
| Agent Evaluation | Evaluate investigation and RCA quality |
| Fault Injection | Simulate infrastructure incidents |
| Smoke Testing | Verify deployment health |

Critical workflows must include both successful and failure-path tests.

Benchmark results and evaluation metrics must be measured and documented. Fabricated results are prohibited.

## 15. Definition of Done

A feature is considered complete when:

- [ ] Functional requirements are satisfied.
- [ ] Acceptance criteria are met.
- [ ] Relevant tests are implemented.
- [ ] All required tests pass.
- [ ] Linting and type checking pass.
- [ ] Authentication and authorization are verified.
- [ ] Error handling is implemented.
- [ ] Logging and observability are implemented where relevant.
- [ ] API and database contracts remain consistent.
- [ ] Documentation is updated.
- [ ] No secrets are exposed.
- [ ] No unresolved critical security issues remain.
- [ ] CI checks pass.
- [ ] The feature is reviewed and merged.

## 16. Development Roadmap

- [ ] M0 — Project Foundation
- [ ] M1 — Authentication & Workspace Management
- [ ] M2 — Infrastructure Integration
- [ ] M3 — Observability & Incident Management
- [ ] M4 — AI Agent & ChatOps
- [ ] M5 — Controlled Remediation
- [ ] M6 — UI/UX Enhancement
- [ ] M7 — DevOps & AWS Cloud Deployment
- [ ] M8 — Security, Testing & Agent Evaluation
- [ ] M9 — Documentation & Portfolio Release

## 17. Project Documentation

| Document | Description |
|---|---|
| SRS.md | Software Requirements Specification |
| SYSTEM_ARCHITECTURE.md | System architecture and components |
| REPOSITORY_STRUCTURE.md | Repository structure |
| DATABASE_DESIGN.md | Database schema and relationships |
| API_SPECIFICATION.md | REST API contracts |
| AGENT_DESIGN.md | AI Agent architecture and workflows |
| INTEGRATION_DESIGN.md | Infrastructure connector architecture |
| UI_UX_DESIGN.md | User interface and user experience |
| DESIGN_SYSTEM.md | Visual and component standards |
| SECURITY_DESIGN.md | Security architecture and policies |
| DEVOPS_CLOUD_DESIGN.md | Infrastructure and deployment |
| TEST_PLAN.md | Testing strategy |
| IMPLEMENTATION_PLAN.md | Implementation milestones |
| AGENTS.md | Coding agent instructions |

The documentation listed above represents the planned engineering specification.

## 18. AI-Assisted Development

AI coding tools may be used to accelerate implementation.

All AI-generated code must follow the approved project requirements, architecture, security policies and coding standards.

AI coding agents must:

- Read relevant specifications before implementation.
- Follow the instructions in AGENTS.md.
- Implement one approved milestone at a time.
- Avoid unapproved architectural changes.
- Avoid unnecessary dependencies.
- Preserve API and database contracts.
- Write and execute relevant tests.
- Report actual verification results.
- Document unresolved issues and limitations.
- Never fabricate completed functionality.

Human review remains responsible for accepting architectural changes, privileged operations and production deployments.

## 19. Project Philosophy

**Observe. Investigate. Understand. Remediate. Verify.**

OpsPilot AI aims to make infrastructure operations more intelligent, transparent, secure and reliable through controlled AI-powered automation.
