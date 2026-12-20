{{- define "game-server.selectorLabels" -}}
app.kubernetes.io/name: {{ .Release.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "game-server.labels" -}}
{{ include "game-server.selectorLabels" . }}
app.kubernetes.io/part-of: homeserver-games
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{- define "game-server.image" -}}
{{ .Values.image.repository }}:{{ .Values.image.tag }}
{{- end }}
