{{- /*
One PVC (<release>-<name>) per entry in volumes. storageClassName "" or unset means the
cluster default (k3s local-path). Argo CD never prunes or deletes them.
*/ -}}
{{- define "game-server.pvcs" -}}
{{- range .Values.volumes }}
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: {{ $.Release.Name }}-{{ .name }}
  labels:
    {{- include "game-server.labels" $ | nindent 4 }}
  annotations:
    # World data survives pruning and deleting the Application.
    argocd.argoproj.io/sync-options: Prune=false,Delete=false
    helm.sh/resource-policy: keep
spec:
  accessModes:
    - ReadWriteOnce
  {{- with $.Values.storageClassName }}
  storageClassName: {{ . }}
  {{- end }}
  resources:
    requests:
      storage: {{ .size }}
{{- end }}
{{- end }}
