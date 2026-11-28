# CI/CD Pipeline Documentation

This repository uses GitHub Actions for automated testing, packaging, and deployment support, and Dependabot for automated dependency updates.

Pull requests target `main`. Render deploys the frontend when changes merge to `main`; backend releases are started manually with `deploy-vps.yml` and use a blue-green swap on one VPS. Some workflows still list a `develop` trigger and contain placeholder deploy jobs, which deploy nothing.

## 🚀 Workflows Overview

### 1. Frontend CI/CD (`frontend.yml`)
**Triggers:** Push/PR to `main` or `develop` with frontend changes

**Jobs:**
- **Test**: Linting, type checking, unit tests with coverage
- **Build**: Create production build artifacts
- **Deploy Staging**: Placeholder job on `develop`
- **Deploy Production**: Placeholder job on `main`

### 2. Backend CI/CD (`backend.yml`)
**Triggers:** Push/PR to `main` or `develop` with backend changes

**Jobs:**
- **Test**: Run pytest with PostgreSQL, generate coverage
- **Security Scan**: Bandit security analysis on pushes to `main`/`develop`
- **Build**: Create wheel package and Docker image on pushes to `main`/`develop`

### 3. VPS Deployment (`deploy-vps.yml`)
**Triggers:** Manual dispatch only

**Jobs:**
- **Deploy to Production VPS**: Sync the repository, write production config, build the idle backend color, snapshot the database, run migrations, wait for readiness, switch Caddy, verify ingress, stop the old color, and refresh `systemd` timers

### 4. Frontend E2E (`e2e.yml`)
**Triggers:** Pull requests to `main` or `develop` with frontend/backend changes, plus manual dispatch

**Jobs:**
- **E2E**: Boot backend + frontend and run Playwright tests

### 5. PR Validation (`pr-validation.yml`)
**Triggers:** All pull requests

**Jobs:**
- **Changes Detection**: Identify which parts of codebase changed
- **PR Validation**: Semantic PR titles, security checks
- **Integration Tests**: Full stack testing when both frontend/backend change

### 6. Release (`release.yml`)
**Triggers:** Git tags starting with `v*`

**Jobs:**
- **Create Release**: Generate GitHub release with changelog
- **Build & Package**: Create release artifacts (frontend build, Docker image)
- **Deploy Production**: Placeholder release-stage job for future production automation

## 🔧 Setup Requirements

### Environment Variables
Set these in your GitHub repository settings:

```
GITHUB_TOKEN  # Automatically provided by GitHub
```

Optional repository variable for moving heavy jobs off GitHub-hosted minutes:

```
HEAVY_RUNNER_LABELS_JSON='["self-hosted","linux","x64","hetzner"]'
```

When that variable is set and the matching runner is registered on the VPS, the heavy Playwright and Docker jobs use the self-hosted runner. When it is unset, they fall back to `ubuntu-latest`.

### Branch Protection Rules
Configure these for `main` branch:
- Require status checks to pass before merging
- Require up-to-date branches before merging
- Include administrators

### Environments
Create these environments in GitHub Settings:
- `production` - Used by VPS deployment and release workflows

## 📝 Development Workflow

### For changes and hotfixes:
1. Create a short-lived branch from `main`
2. Open a PR to `main`; CI runs validation and tests
3. Rebase onto `origin/main`, then merge after checks pass
4. Run `deploy-vps.yml` manually for backend changes; deploy additive backend changes before the frontend changes that need them

### Dependency Updates:
1. Dependabot opens frontend and backend dependency PRs on the configured weekly schedule
2. CI validates the update PRs like any other change
3. Review and merge selectively

## 🧪 Testing Strategy

### Frontend Tests
- **Unit Tests**: Vitest with React Testing Library
- **Coverage**: 80% minimum threshold
- **Linting**: ESLint with React hooks plugin
- **Type Checking**: TypeScript strict mode

### Backend Tests
- **Unit Tests**: pytest with async support
- **Integration Tests**: Full database testing
- **Coverage**: 80% minimum threshold
- **Security**: Bandit static analysis

### Integration Tests
- **API Testing**: Automated endpoint validation
- **Health Checks**: Service availability verification

## 🚢 Deployment Strategy

There is no staging environment.

### Production
- **Backend**: Manual `workflow_dispatch` via `deploy-vps.yml` to a Hetzner VPS
- **Frontend**: Render's Git integration, from `main`
- **Design**: [RFC 0011](../backend/docs/rfcs/0011-zero-downtime-backend-deploys.md)

### Rollback
- A build that never becomes ready fails the deploy before traffic moves
- If ingress verification fails after the switch, the workflow points Caddy back to the previous color and verifies it
- For a manual rollback, run `bash backend/deploy/blue-green.sh rollback` on the VPS, verify ingress, then run `bash backend/deploy/blue-green.sh stop-inactive`
- Rolling back code does not reverse migrations, so migrations must work with both versions

## 📊 Monitoring and Notifications

### Success Notifications
- Successful deployments create GitHub Deployment status
- Coverage reports uploaded to Codecov (optional)

### Failure Notifications
- Failed builds/deployments notify via GitHub notifications
- Security scan results stored as artifacts

## 🔒 Security Features

### Automated Security Scanning
- **Bandit**: Python security linting
- **Sensitive File Detection**: Prevents committing secrets
- **Dependency Vulnerability**: Dependabot version and security updates

### Best Practices
- No hardcoded secrets in code
- Environment-specific configuration
- Minimal Docker image permissions

## 🆘 Troubleshooting

### Common Issues
1. **Test Failures**: Check logs in Actions tab
2. **Build Failures**: Verify dependencies and lock files
3. **Deployment Failures**: Check environment variables and permissions

### Debug Steps
1. Check workflow logs in GitHub Actions
2. Verify all required secrets are set
3. Ensure branch protection rules allow the workflow
4. Test locally with same Node.js/Python versions
