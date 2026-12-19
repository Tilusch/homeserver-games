{{- define "game-server.service" -}}
{{- $service := .Values.service | default dict }}
{{- $type := $service.type | default "LoadBalancer" -}}
apiVersion: v1
kind: Service
metadata:
  name: {{ .Release.Name }}
  labels:
    {{- include "game-server.labels" . | nindent 4 }}
  {{- with $service.annotations }}
  annotations:
    {{- toYaml . | nindent 4 }}
  {{- end }}
spec:
  type: {{ $type }}
  {{- if eq $type "LoadBalancer" }}
  externalTrafficPolicy: {{ $service.externalTrafficPolicy | default "Local" }}
  {{- end }}
  selector:
    {{- include "game-server.selectorLabels" . | nindent 4 }}
  ports:
    {{- range .Values.ports }}
    - name: {{ .name }}
      port: {{ .port }}
      targetPort: {{ .name }}
      protocol: {{ .protocol | default "TCP" }}
    {{- end }}
{{- end }}
