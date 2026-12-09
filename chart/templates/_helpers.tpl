{{- define "game.selectorLabels" -}}
app.kubernetes.io/name: {{ .Release.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "game.labels" -}}
{{ include "game.selectorLabels" . }}
app.kubernetes.io/part-of: homeserver-games
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}
