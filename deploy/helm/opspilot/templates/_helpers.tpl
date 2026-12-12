{{- define "opspilot.backendEnv" -}}
- name: POSTGRES_PASSWORD
  valueFrom:
    secretKeyRef:
      name: {{ .Values.databaseSecret }}
      key: password
- name: PUBLIC_ORIGIN
  value: {{ quote .Values.publicOrigin }}
- name: CACHE_ANALYTICS_ENABLED
  value: {{ quote .Values.cacheAnalyticsEnabled }}
- name: SECURITY_CENTER_ENABLED
  value: {{ quote .Values.securityCenterEnabled }}
- name: RUNBOOKS_ENABLED
  value: {{ quote .Values.runbooksEnabled }}
- name: AWS_READ_ENABLED
  value: {{ quote .Values.awsReadEnabled }}
- name: GITHUB_READ_ENABLED
  value: {{ quote .Values.githubReadEnabled }}
{{- end -}}

{{- define "opspilot.runtimeSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{- define "opspilot.schemaInit" -}}
- name: wait-schema
  image: {{ .Values.images.backend }}
  imagePullPolicy: {{ .Values.pullPolicy }}
  command:
    - python
    - -c
    - |
      import subprocess
      import time
      for _ in range(90):
          completed = subprocess.run(["alembic", "current", "--check-heads"], capture_output=True)
          if completed.returncode == 0:
              break
          time.sleep(2)
      else:
          raise SystemExit("Database migration did not reach head")
  env: {{ include "opspilot.backendEnv" . | nindent 4 }}
  securityContext: {{ include "opspilot.runtimeSecurity" . | nindent 4 }}
{{- end -}}
