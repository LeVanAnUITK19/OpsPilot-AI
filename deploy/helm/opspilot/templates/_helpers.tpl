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
