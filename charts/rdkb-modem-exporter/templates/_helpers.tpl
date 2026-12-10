{{- define "rdkb.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "rdkb.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "rdkb.selectorLabels" -}}
app.kubernetes.io/name: {{ include "rdkb.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "rdkb.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "rdkb.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "rdkb.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "rdkb.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{- define "rdkb.image" -}}
{{- $tag := default .Chart.AppVersion .Values.image.tag -}}
{{- if .Values.image.digest -}}
{{- printf "%s:%s@%s" .Values.image.repository $tag .Values.image.digest -}}
{{- else -}}
{{- printf "%s:%s" .Values.image.repository $tag -}}
{{- end -}}
{{- end -}}

{{/* Name of the Secret the pod reads: an existing one, or the one the chart renders. */}}
{{- define "rdkb.secretName" -}}
{{- if .Values.existingSecret -}}{{ .Values.existingSecret }}{{- else -}}{{ include "rdkb.fullname" . }}{{- end -}}
{{- end -}}

{{- define "rdkb.chartSecret" -}}
{{- if and (not .Values.existingSecret) (or .Values.modem.password (and .Values.web.auth.enabled .Values.web.auth.password)) -}}true{{- end -}}
{{- end -}}

{{/* Scrape credentials are wanted only when /metrics itself is protected. */}}
{{- define "rdkb.metricsBasicAuth" -}}
{{- if and .Values.web.auth.enabled .Values.web.auth.metrics -}}true{{- end -}}
{{- end -}}
