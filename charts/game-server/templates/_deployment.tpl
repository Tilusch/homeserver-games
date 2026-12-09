{{- /*
The game server Deployment, with one container named "server".

Call it from a game chart with a dict: "root" is the chart's context, "pod" is optional
and adds the game's own pieces: annotations, initContainers, command, args,
volumeMounts (server container) and volumes. Extra mounts and volumes come before the PVCs.

Values, from games/<game>/values.yaml:
  image          repository, tag, pullPolicy (default IfNotPresent)
  env            plain variables. Quote every value ("16", "true"): Helm turns unquoted
                 numbers into floats. A list is joined with ";" ([a, b] -> "a;b").
  existingSecret Secret whose keys become variables (passwords). Made by hand, never in Git.
  ports          name (lowercase, max 15 characters), port, protocol (default TCP)
  volumes        one PVC each, see _pvc.tpl: name, mountPath, size
  podSecurityContext, resources
  terminationGracePeriodSeconds   time to save the world after SIGTERM (default 120)
*/ -}}
{{- define "game-server.deployment" -}}
{{- $root := .root }}
{{- $pod := .pod | default dict }}
{{- if hasKey $pod "Error" }}
{{- fail (printf "pod additions are not valid YAML: %s" $pod.Error) }}
{{- end }}
{{- with $root -}}
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ .Release.Name }}
  labels:
    {{- include "game-server.labels" . | nindent 4 }}
spec:
  replicas: 1
  strategy:
    type: Recreate   # never two servers on the same world volume
  selector:
    matchLabels:
      {{- include "game-server.selectorLabels" . | nindent 6 }}
  template:
    metadata:
      labels:
        {{- include "game-server.selectorLabels" . | nindent 8 }}
      {{- with $pod.annotations }}
      annotations:
        {{- toYaml . | nindent 8 }}
      {{- end }}
    spec:
      terminationGracePeriodSeconds: {{ .Values.terminationGracePeriodSeconds | default 120 }}
      {{- with .Values.podSecurityContext }}
      securityContext:
        {{- toYaml . | nindent 8 }}
      {{- end }}
      {{- with $pod.initContainers }}
      initContainers:
        {{- toYaml . | nindent 8 }}
      {{- end }}
      containers:
        - name: server
          image: {{ include "game-server.image" . | quote }}
          imagePullPolicy: {{ .Values.image.pullPolicy | default "IfNotPresent" }}
          {{- with $pod.command }}
          command:
            {{- toYaml . | nindent 12 }}
          {{- end }}
          {{- with $pod.args }}
          args:
            {{- toYaml . | nindent 12 }}
          {{- end }}
          {{- with .Values.env }}
          env:
            {{- range $name, $value := . }}
            - name: {{ $name }}
              {{- if kindIs "slice" $value }}
              value: {{ join ";" $value | quote }}
              {{- else }}
              value: {{ $value | toString | quote }}
              {{- end }}
            {{- end }}
          {{- end }}
          {{- with .Values.existingSecret }}
          envFrom:
            - secretRef:
                name: {{ . }}
          {{- end }}
          ports:
            {{- range .Values.ports }}
            - name: {{ .name }}
              containerPort: {{ .port }}
              protocol: {{ .protocol | default "TCP" }}
            {{- end }}
          securityContext:
            allowPrivilegeEscalation: false
          {{- with .Values.resources }}
          resources:
            {{- toYaml . | nindent 12 }}
          {{- end }}
          volumeMounts:
            {{- with $pod.volumeMounts }}
            {{- toYaml . | nindent 12 }}
            {{- end }}
            {{- range .Values.volumes }}
            - name: {{ .name }}
              mountPath: {{ .mountPath }}
            {{- end }}
      volumes:
        {{- with $pod.volumes }}
        {{- toYaml . | nindent 8 }}
        {{- end }}
        {{- range .Values.volumes }}
        - name: {{ .name }}
          persistentVolumeClaim:
            claimName: {{ $root.Release.Name }}-{{ .name }}
        {{- end }}
{{- end }}
{{- end }}
