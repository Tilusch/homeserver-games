{{- define "vintage-story.files" -}}
{{- range $path, $_ := .Files.Glob "files/**" }}
{{- $relative := trimPrefix "files/" $path }}
{{ $relative | replace "/" "__" | quote }}: {{ $relative | quote }}
{{- end }}
{{- end }}
