// settlesafe-ml (PLAN §4.12, D4): retrain the test-failure model on the latest mutation corpus, compare it with the
// model ml-service is serving, and promote it only if it is better (ml/registry.py). Every decision is logged
// as an `ml.train` event (promoted or refused, with the reason).
pipeline {
  agent any
  options {
    disableConcurrentBuilds()
    timestamps()
    timeout(time: 60, unit: 'MINUTES')
  }
  parameters {
    string(name: 'CORPUS', defaultValue: '/var/lib/jenkins/settlesafe-history/mutation/corpus-latest.jsonl',
           description: 'Mutation corpus (jsonl)')
    booleanParam(name: 'FORCE_REFUSE_DRILL', defaultValue: false,
                 description: 'Train on a 25% sample so the registry refuses it (demo of the refusal path)')
  }
  environment {
    VENV = '/opt/settlesafe-ci/venv'
    ML_URL = 'http://127.0.0.1:30090'
    ML_REPO = 'hades504/settlesafe-ml'
  }
  stages {
    stage('Data') {
      steps {
        sh '''
          rm -rf reports && mkdir -p reports ml/data/mutation
          if [ "$FORCE_REFUSE_DRILL" = true ]; then
            awk 'NR % 4 == 0' "$CORPUS" > ml/data/mutation/corpus.jsonl
          else
            cp "$CORPUS" ml/data/mutation/corpus.jsonl
          fi
          wc -l < ml/data/mutation/corpus.jsonl
        '''
        script { env.VERSION = "testsel_v${(env.BUILD_NUMBER as int) + 1}" }
      }
    }
    stage('Train') {
      steps {
        sh '"$VENV/bin/python" -W ignore -m ml.testsel.train --corpus ml/data/mutation/corpus.jsonl --version "$VERSION"'
      }
    }
    stage('Evaluate & decide') {
      steps {
        sh '''"$VENV/bin/python" -m ml.registry --kind testsel --candidate "ml/models/$VERSION.metrics.json" \
                --current-url "$ML_URL" --out reports/ml_decision.json'''
        script {
          def d = readJSON file: 'reports/ml_decision.json'
          env.PROMOTED = d.promoted ? '1' : '0'
          currentBuild.description = "${env.VERSION}: ${d.promoted ? 'PROMOTED' : 'refused'} (${d.reason})"
        }
      }
    }
    stage('Promote') {
      when { environment name: 'PROMOTED', value: '1' }
      steps {
        script {
          def risk = sh(returnStdout: true, script: "curl -s \"$ML_URL/model-info\" | jq -r '.risk.version // \"risk_lr_v1\"'").trim()
          env.ML_IMAGE = "${env.ML_REPO}:${risk}-${env.VERSION}"
        }
        sh 'docker build -q -f Dockerfile.ml -t "$ML_IMAGE" .'
        withVault(vaultSecrets: [[path: 'secret/ci/dockerhub', engineVersion: 2, secretValues: [
            [envVar: 'DH_USER', vaultKey: 'username'], [envVar: 'DH_TOKEN', vaultKey: 'token']]]]) {
          sh 'echo "$DH_TOKEN" | docker login -u "$DH_USER" --password-stdin'
          retry(2) { sh 'docker push "$ML_IMAGE"' }
        }
        sh '''
          kubectl -n ml set env deploy/ml-service TESTSEL_MODEL_FILE="$VERSION.joblib"
          kubectl -n ml set image deploy/ml-service ml-service="$ML_IMAGE"
          kubectl -n ml rollout status deploy/ml-service --timeout=180s
          for i in $(seq 1 20); do
            curl -sf "$ML_URL/model-info" | jq -e --arg v "$VERSION" '.testsel.version == $v' && break; sleep 3
          done
        '''
      }
    }
  }
  post {
    always {
      script {
        if (fileExists('reports/ml_decision.json')) {
          def d = readJSON file: 'reports/ml_decision.json'
          writeJSON file: 'reports/ml_event.json', json: [
            model: 'testsel', version: env.VERSION, promoted: d.promoted, reason: d.reason,
            metrics: d.candidate, baseline_metrics: d.current, build_number: env.BUILD_NUMBER,
            image: env.ML_IMAGE, result: currentBuild.currentResult]
          sh '"$VENV/bin/python" -m ci.scripts.post_event ml.train --json reports/ml_event.json || true'
        }
      }
      archiveArtifacts artifacts: 'reports/*.json, ml/models/testsel_v*.metrics.json', allowEmptyArchive: true
    }
  }
}
