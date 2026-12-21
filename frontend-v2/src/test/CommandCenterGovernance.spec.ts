import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElMessageBox } from 'element-plus'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getRemoteExecutionAccess: vi.fn(), planRemoteExecution: vi.fn(), executeRemoteStep: vi.fn(),
  downloadCommandCenterArtifact: vi.fn(), approveCommandCenterMission: vi.fn(), approveCommandCenterCompensation: vi.fn(),
  approveCommandCenterStep: vi.fn(), approveCommandCenterMemoryCandidate: vi.fn(),
  cancelCommandCenterMission: vi.fn(), createCommandCenterMission: vi.fn(),
  getCommandCenterAgentSpace: vi.fn(), getCommandCenterMission: vi.fn(),
  getCommandCenterProductionHealth: vi.fn(), getCommandCenterSummary: vi.fn(), listCommandCenterMessages: vi.fn(),
  listCommandCenterMemoryCandidates: vi.fn(), listCommandCenterMissions: vi.fn(),
  listCommandCenterTaskWorkbench: vi.fn(), rejectCommandCenterMemoryCandidate: vi.fn(),
  rejectCommandCenterMission: vi.fn(), rejectCommandCenterCompensation: vi.fn(),
  rejectCommandCenterStep: vi.fn(), sendCommandCenterFeedback: vi.fn()
}))

vi.mock('@/api/commandCenter', () => api)
vi.mock('@/api/projects', () => ({
  getProjects: vi.fn().mockResolvedValue({ projects: [{ id: 'project-1', name: '生产系统', project_type: 'software', status: 'active' }] })
}))
const auth = vi.hoisted(() => ({ isAdmin: true, user: { id: 1 }, authMode: 'development' }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => auth }))

import CommandCenter from '@/views/CommandCenter.vue'

const mission = {
  id: 'mission-12345678', title: '生产配置发布', objective: '受控发布并验证健康状态',
  status: 'waiting_feedback', priority: 'high', project_id: 'project-1', mission_type: 'software',
  plan_version: 3, approval_status: 'approved', created_at: '2026-09-16T00:00:00Z', updated_at: '2026-09-16T00:10:00Z',
  mission_run: { id: 'mrun-1234567890', mission_id: 'mission-12345678', correlation_id: 'mission-trace-123456', status: 'waiting_feedback', active_plan_version: 3, created_at: '2026-09-16T00:00:00Z', updated_at: '2026-09-16T00:10:00Z' },
  planning_context: { id: 'binding-1', mission_id: 'mission-12345678', plan_version: 3, step_id: '', purpose: 'planning', agent_id: 'optimus', context_pack_version: 1, status: 'ready', item_count: 3, citation_count: 2, source_types: ['project'], citations: [], created_at: '2026-09-16T00:00:00Z', updated_at: '2026-09-16T00:00:00Z' },
  plan: { summary: '先备份再发布', risk_level: 'high', plan_quality: { status: 'pass', score: 96, blockers: [], warnings: [], suggestions: [], checked_rules: ['dependencies'] } },
  approval: { decision: 'approved' },
  steps: [{
    id: 'step-1', mission_id: 'mission-12345678', order_index: 1, phase: 'release', title: '更新生产配置', description: '使用受控配置进行发布',
    task_type: 'operations', agent_id: 'optimus', executor: 'openclaw', status: 'failed', dependencies: [],
    risk_class: 'L3', side_effect: true, resources: ['production-config'], idempotency_key: 'mission:step:1', rollback_plan: '恢复上一版配置',
    required_tools: ['deployment'], deliverables: ['发布回执'], acceptance_criteria: ['健康检查通过'], evidence_required: ['healthcheck'],
    artifacts: [{ id: 'artifact-1', step_id: 'step-1', artifact_type: 'log', title: '发布日志', uri: 'artifact://release', created_at: '2026-09-16T00:08:00Z' }],
    evidence: [{ id: 'evidence-1', step_id: 'step-1', evidence_type: 'healthcheck', source_ref: 'health://failed', summary: '健康检查失败', collected_by: 'optimus', collected_at: '2026-09-16T00:09:00Z', confidence: 1 }],
    acceptance_gate: { id: 'gate-step', step_id: 'step-1', gate_type: 'execution_evidence', mode: 'strict', enforced: true, status: 'blocked', accepted: false, score: 45, blockers: ['健康检查未通过'], warnings: [], evaluated_by: 'command-center', evaluated_at: '2026-09-16T00:09:00Z' },
    effects: [{ id: 'effect-1', step_id: 'step-1', effect_key: 'config-update', resource: 'production-config', action: '更新配置', status: 'applied', idempotency_key: 'mission:step:1', receipt_ref: 'ops:1', evidence_refs: ['health://failed'] }],
    compensations: [{ id: 'comp-1', mission_id: 'mission-12345678', plan_version: 3, step_id: 'step-1', effect_id: 'effect-1', compensation_type: 'restore', instructions: '恢复上一版配置', resource: 'production-config', contract_hash: 'abcdef1234567890', idempotency_key: 'compensate:mission:step:1', status: 'pending_approval', attempts: 0 }],
    routing_decision: { mode: 'shadow', enforced: false, policy_version: 'dr-shadow-v1', phase: 'dispatch', action: 'delegate', reason_code: 'registered_agent_match', detail: '按已批准计划交给具备对应能力的 Agent', attempt: 2, actual_executor: 'openclaw', actual_agent_id: 'optimus' },
    result: { error: '健康检查失败', decision_shadow: { mode: 'shadow', enforced: false, policy_version: 'dr-shadow-v1', phase: 'completion', action: 'inspect', reason_code: 'effect_requires_inspection', detail: '先核验副作用和回执，再判断恢复方式', attempt: 2, actual_executor: 'openclaw', actual_agent_id: 'optimus', consecutive_failures: 2, repeated_failure: true } }
  }],
  artifacts: [{ id: 'artifact-1', step_id: 'step-1', artifact_type: 'log', title: '发布日志', uri: 'artifact://release', created_at: '2026-09-16T00:08:00Z' }],
  evidence: [{ id: 'evidence-1', step_id: 'step-1', evidence_type: 'healthcheck', source_ref: 'health://failed', summary: '健康检查失败', collected_by: 'optimus', collected_at: '2026-09-16T00:09:00Z', confidence: 1 }],
  acceptance_gates: [{ id: 'gate-step', step_id: 'step-1', gate_type: 'execution_evidence', mode: 'strict', enforced: true, status: 'blocked', accepted: false, score: 45, blockers: ['健康检查未通过'], warnings: [], evaluated_by: 'command-center', evaluated_at: '2026-09-16T00:09:00Z' }],
  effects: [{ id: 'effect-1', step_id: 'step-1', effect_key: 'config-update', resource: 'production-config', action: '更新配置', status: 'applied', idempotency_key: 'mission:step:1', receipt_ref: 'ops:1', evidence_refs: ['health://failed'] }],
  compensations: [{ id: 'comp-1', mission_id: 'mission-12345678', plan_version: 3, step_id: 'step-1', effect_id: 'effect-1', compensation_type: 'restore', instructions: '恢复上一版配置', resource: 'production-config', contract_hash: 'abcdef1234567890', idempotency_key: 'compensate:mission:step:1', status: 'pending_approval', attempts: 0 }],
  delivery_gate: { id: 'gate-delivery', step_id: '', gate_type: 'delivery_evidence', mode: 'strict', enforced: true, status: 'blocked', accepted: false, score: 40, blockers: ['存在未解决补偿'], warnings: [], evaluated_by: 'command-center', evaluated_at: '2026-09-16T00:10:00Z' },
  events: []
}

describe('Command Center governance presentation', () => {
  afterEach(() => vi.clearAllMocks())

  beforeEach(() => {
    auth.isAdmin = true
    auth.authMode = 'development'
    api.getRemoteExecutionAccess.mockResolvedValue({ enabled: false, blockers: ['production_login_required'], nodes: [] })
    api.getCommandCenterSummary.mockResolvedValue({ total: 1, active: 1, pending_approvals: 0, pending_step_approvals: 0, pending_compensations: 1, outbox_pending: 0, context_ready: 1, context_degraded: 0, context_by_status: {}, discussion_count: 0, clarification_pending: 0, routed_by_intent: {}, memory_candidates: { total: 0, pending_review: 0, published: 0, rejected: 0, by_status: {} }, by_status: {} })
    api.getCommandCenterProductionHealth.mockResolvedValue({ status: 'ready', storage: { backend: 'postgresql', source_of_truth: 'postgresql:///team_dashboard', capabilities: { multi_instance: true } }, storage_runtime: { backend: 'postgresql', connection_mode: 'threaded_pool', pool: { min_size: 1, max_size: 10, in_use: 1, peak_in_use: 4, acquire_timeouts_total: 0, connection_failures_total: 0, acquire_wait_ms_average: 2, acquire_wait_ms_max: 8 } }, work_runs: { backend: 'postgresql', total: 24, active: 1, expired_active_leases: 0, retry_attempts: 2, failed: 0, lease_reclaims: 1 }, workflow_runtime: { checkpoint_storage: { status: 'ready', backend: 'postgresql', installed_version: 9, required_version: 9, runtime_ddl: false } }, workers: { status: 'ready', required: 2, live: 2, stale: 0, stale_after_seconds: 20, workers: [] } })
    api.listCommandCenterTaskWorkbench.mockResolvedValue({ items: [{ mission_id: mission.id, mission_title: mission.title, mission_status: mission.status, mission_type: 'software', project_id: 'project-1', project_name: '生产系统', objective: mission.objective, approval_status: 'approved', current_agent_id: 'optimus', current_agent_name: '擎天柱', active_step: mission.steps[0], steps_summary: { total: 1, completed: 0, running: 0, failed: 1, pending: 0 }, linked_tasks: [], progress: 40, updated_at: mission.updated_at, waiting_reason: '等待补偿' }], total: 1 })
    api.listCommandCenterMissions.mockResolvedValue({ missions: [mission], total: 1 })
    api.getCommandCenterMission.mockResolvedValue(mission)
    api.listCommandCenterMemoryCandidates.mockResolvedValue({ candidates: [], total: 0, can_review: true, summary: { total: 0, pending_review: 0, published: 0, rejected: 0, by_status: {} } })
    api.listCommandCenterMessages.mockResolvedValue({ messages: [], total: 0 })
    api.getCommandCenterAgentSpace.mockResolvedValue({ commander: 'optimus', single_entry: true, mission: { id: mission.id, title: mission.title, status: mission.status, progress: 40, active_step: mission.steps[0] }, nodes: [], edges: [], lanes: [], updated_at: mission.updated_at })

  })

  async function mountCenter() {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/command-center', component: { template: '<div />' } }]
    })
    await router.push('/command-center')
    await router.isReady()
    const wrapper = mount(CommandCenter, { attachTo: document.body, global: { plugins: [ElementPlus, router] } })
    await flushPromises()
    return wrapper
  }

  const node = { node_id: 'mini-east', tailscale_id: 'nPrivateIdentifier', eligible: true, blockers: [] }
  const access = { enabled: true, blockers: [], nodes: [node] }
  const snapshot = {
    node_id: node.node_id, operation: 'host.info', request_id: 'remote-example', run_id: 'run-123',
    step_id: 'step-1', plan_version: 3, attempt: 1, status: 'unknown', label: '等待远端核实',
    remote_outcome: 'succeeded', stop_status: 'unknown', updated_at: mission.updated_at,
    sequence: 8, summary: '已取得操作系统版本回执',
    events: [{ sequence: 7, label: '节点已受理', at: mission.created_at }]
  }
  const remoteStep = {
    ...mission.steps[0], task_type: 'cluster_operation', executor: 'cluster-readonly-v1',
    plan_version: 3, status: 'ready', approval_required: true, side_effect: false,
    input: { cluster_operation: { request_id: snapshot.request_id, operation: 'host.info', node_id: node.node_id, tailscale_id: node.tailscale_id } }
  }
  const grant = {
    id: 'step-approval-pilot', contract_hash: '4'.repeat(64), status: 'approved',
    step_id: remoteStep.id, mission_id: mission.id, plan_version: 3,
    expires_at: '2099-09-16T00:00:00Z', consumed: false
  }

  it('shows authoritative remote history separately from stop evidence without firing an action', async () => {
    api.getCommandCenterMission.mockResolvedValue({ ...mission, remote_executions: [snapshot] })
    api.listCommandCenterTaskWorkbench.mockResolvedValue({ items: [{
      mission_id: mission.id, mission_title: mission.title, mission_status: mission.status,
      mission_type: 'software', linked_tasks: [], remote_executions: [snapshot]
    }], total: 1 })
    const wrapper = await mountCenter()
    try {
      expect(wrapper.get('.mission-item').text()).toContain('mini-east')
      expect(wrapper.get('.mission-item').text()).toContain('等待远端核实')
      const detail = wrapper.get('.remote-record')
      for (const datum of ['mini-east', '等待远端核实', '#8', '已取得操作系统版本回执', '节点已受理', '执行结果', '成功', '停止状态', '未确认']) {
        expect(detail.text()).toContain(datum)
      }
      expect(detail.get('time').attributes('datetime')).toBe(snapshot.updated_at)
      expect(api.planRemoteExecution).not.toHaveBeenCalled()
      expect(api.executeRemoteStep).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('only offers eligible nodes and opens a returned plan for separate approval', async () => {
    auth.authMode = 'production'
    api.getRemoteExecutionAccess.mockResolvedValue({ ...access, nodes: [node, {
      node_id: 'mini-west', tailscale_id: 'nHidden', eligible: false, blockers: ['maintenance']
    }] })
    api.planRemoteExecution.mockResolvedValue({ ...mission, title: '节点系统信息检查', status: 'awaiting_approval', steps: [remoteStep] })
    const wrapper = await mountCenter()
    try {
      await wrapper.findAll('[role="tab"]').find(tab => tab.text() === '新建任务')!.trigger('click')
      expect(wrapper.find('.remote-record').exists()).toBe(false)
      expect(wrapper.get('.remote-plan').text()).toContain('维护')
      expect(wrapper.html()).not.toContain(node.tailscale_id)
      expect(wrapper.findAll('.remote-plan button')).toHaveLength(1)
      expect(api.planRemoteExecution).not.toHaveBeenCalled()
      await wrapper.get('.remote-plan button').trigger('click')
      await flushPromises()
      expect(api.planRemoteExecution).toHaveBeenCalledWith({
        request_id: expect.stringMatching(/^remote-[0-9a-f-]{32,36}$/i),
        node_id: node.node_id, tailscale_id: node.tailscale_id
      })
      expect(wrapper.get('.approval-panel').isVisible()).toBe(true)
      expect(wrapper.get('.mission-detail').text()).toContain('节点系统信息检查')
      expect(api.approveCommandCenterMission).not.toHaveBeenCalled()
      expect(api.executeRemoteStep).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it.each([false, true])('requests approval or executes explicitly for an eligible ready step (approved=%s)', async approved => {
    auth.authMode = 'production'
    api.getRemoteExecutionAccess.mockResolvedValue(access)
    const step_approval = approved ? grant : undefined
    api.getCommandCenterMission.mockResolvedValue({
      ...mission, status: 'running', steps: [{ ...remoteStep, step_approval }],
      remote_executions: [{ ...snapshot, run_id: '', status: 'registered', label: '已登记', attempt: 0,
        summary: '', remote_outcome: 'not_sent', stop_status: 'none', sequence: 1, events: [] }]
    })
    api.executeRemoteStep.mockResolvedValue({ ...mission, remote_executions: [snapshot] })
    const wrapper = await mountCenter()
    try {
      const button = wrapper.get('.remote-step button')
      expect(button.text()).toBe(approved ? '执行只读检查' : '申请步骤审批')
      expect(wrapper.get('.remote-record').text()).toContain('未派发')
      expect(wrapper.get('.remote-record').text()).toContain('未请求停止')
      expect(api.executeRemoteStep).not.toHaveBeenCalled()
      await button.trigger('click')
      await flushPromises()
      expect(api.executeRemoteStep).toHaveBeenCalledTimes(1)
      expect(api.executeRemoteStep).toHaveBeenCalledWith(mission.id, remoteStep.id, approved
        ? { approval_id: grant.id, contract_hash: grant.contract_hash }
        : {})
      expect(wrapper.get('.remote-record').text()).toContain(snapshot.summary)
      expect(wrapper.find('.remote-step button').exists()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it.each(['id', 'contract_hash'])('blocks an approved execution with missing %s', async field => {
    auth.authMode = 'production'
    api.getRemoteExecutionAccess.mockResolvedValue(access)
    api.getCommandCenterMission.mockResolvedValue({
      ...mission, status: 'running', steps: [{ ...remoteStep, step_approval: { ...grant, [field]: '' } }]
    })
    const wrapper = await mountCenter()
    try {
      expect(wrapper.get('.remote-step').text()).toContain('授权')
      expect(wrapper.find('.remote-step button').exists()).toBe(false)
      expect(api.executeRemoteStep).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it.each(['dispatching', 'unverified', 'confirmed'])('does not reissue a %s request even if the step still reads ready', async status => {
    auth.authMode = 'production'
    api.getRemoteExecutionAccess.mockResolvedValue(access)
    api.getCommandCenterMission.mockResolvedValue({
      ...mission, status: 'running', steps: [remoteStep],
      remote_executions: [{ ...snapshot, status }]
    })
    const wrapper = await mountCenter()
    try {
      expect(wrapper.get('.remote-step').text()).toContain('核对结果')
      expect(wrapper.find('.remote-step button').exists()).toBe(false)
      expect(api.executeRemoteStep).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it.each([
    ['disabled', '正式'], ['forbidden', '无法'], ['member', '管理员'], ['mismatch', '身份']
  ])('keeps the ordinary workspace usable when remote access is %s', async (reason, message) => {
    auth.authMode = 'production'
    auth.isAdmin = reason !== 'member'
    api.getCommandCenterMission.mockResolvedValue({ ...mission, status: 'running', steps: [remoteStep] })
    if (reason === 'forbidden') api.getRemoteExecutionAccess.mockRejectedValue({ response: { status: 403 }, message: 'secret-detail' })
    if (reason === 'mismatch') api.getRemoteExecutionAccess.mockResolvedValue({ ...access, nodes: [{ ...node, tailscale_id: 'nChanged' }] })
    const wrapper = await mountCenter()
    try {
      expect(wrapper.get('.mission-item').text()).toContain(mission.title)
      expect(wrapper.get('.remote-step').text()).toContain(message)
      expect(wrapper.find('.remote-step button').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('secret-detail')
      if (reason === 'member') expect(api.getRemoteExecutionAccess).not.toHaveBeenCalled()
      expect(api.executeRemoteStep).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('shows measured steps and the actual wait on each surface without inventing progress for idle agents or unplanned work', async () => {
    const pending = { total: 0, completed: 0, running: 0, failed: 0, pending: 0, waiting_dependency: 0, waiting_approval: 0, cancelled: 0 }
    const item = {
      mission_id: mission.id, mission_title: mission.title, mission_status: 'running',
      mission_type: 'software', project_name: '生产系统', linked_tasks: [],
      current_agent_id: 'optimus', current_agent_name: '擎天柱', active_step: null,
      steps_summary: { ...pending, total: 4, completed: 1, waiting_dependency: 3 },
      execution_label: '等待前置步骤', waiting_reason: '备份尚未生成', progress: 75
    }
    api.listCommandCenterTaskWorkbench.mockResolvedValue({ items: [
      item,
      { ...item, mission_id: 'new', mission_title: '新任务', mission_status: 'planning',
        steps_summary: pending, execution_label: '规划中', waiting_reason: '', progress: 0 }
    ], total: 2 })
    const node = {
      id: 'optimus', agent_id: 'optimus', name: '擎天柱', is_commander: true, lane: 'commander',
      x: 50, y: 20, status: 'assigned', current_task: '审批部署', active_mission_count: 1,
      steps_summary: { ...pending, total: 2, completed: 1, waiting_approval: 1 },
      execution_label: '等待步骤审批', waiting_reason: '需要确认发布范围', progress: 75
    }
    api.getCommandCenterAgentSpace.mockResolvedValue({ mission: { id: mission.id, title: mission.title }, edges: [], lanes: [], nodes: [
      node,
      { ...node, id: 'idle', agent_id: 'idle', name: '空闲成员', is_commander: false, status: 'idle',
        current_task: '', active_mission_count: 0, steps_summary: pending, execution_label: '', waiting_reason: '', progress: 0 }
    ] })
    const wrapper = await mountCenter()
    try {
      const [active, planning] = wrapper.findAll('.mission-item')
      expect(active!.text()).toContain('等待前置步骤')
      expect(active!.text()).toContain('备份尚未生成')
      expect(active!.text()).toContain('擎天柱')
      expect(active!.text()).toContain('1/4')
      expect(active!.get('.mission-progress span').attributes('style')).toContain('25%')
      expect(active!.text()).not.toContain('等待擎天柱规划')
      expect(planning!.text()).not.toContain('0/0')
      expect(planning!.find('.mission-progress').exists()).toBe(false)
      await wrapper.findAll('[role="tab"]').find(tab => tab.text() === '智能体团队')!.trigger('click')
      await flushPromises()
      for (const selector of ['.space-node', 'button.agent-status-row']) {
        const [worker, idle] = wrapper.findAll(selector)
        expect(worker!.text()).toContain('等待步骤审批')
        expect(worker!.text()).toContain('1/2')
        expect(worker!.text()).not.toContain('75%')
        expect(idle!.text()).toContain('待命')
        expect(idle!.text()).not.toMatch(/0\/0|0%/)
        expect(idle!.find('.space-node-progress, .el-progress').exists()).toBe(false)
      }
      expect(wrapper.get('.space-inspector').text()).toContain('等待步骤审批')
      expect(wrapper.get('.space-inspector').text()).toContain('需要确认发布范围')
      expect(wrapper.get('button.agent-status-row').text()).toContain('需要确认发布范围')
      expect(wrapper.get('.space-node-progress span').attributes('style')).toContain('50%')
      expect(wrapper.get('.agent-progress-cell [role="progressbar"]').attributes('aria-valuenow')).toBe('50')
    } finally {
      wrapper.unmount()
    }
  })

  it('renders lifecycle, control point, evidence gate, effect journal and compensation', async () => {
    const wrapper = await mountCenter()

    // Moving between views must retain draft state and leave business actions untouched.
    const openView = async (label: string) => {
      await wrapper.findAll('[role="tab"]').find(tab => tab.text() === label)!.trigger('click')
      await flushPromises()
    }
    expect(wrapper.find('[data-workspace-panel="workshop"]').exists()).toBe(true)
    expect(wrapper.find('[data-workspace-panel="workshop"]').isVisible()).toBe(true)
    await openView('智能体团队')
    expect(wrapper.find('.space-panel').isVisible()).toBe(true)
    expect(wrapper.find('[data-workspace-panel="workshop"]').isVisible()).toBe(false)
    await openView('新建任务')
    const draftGoal = wrapper.find('textarea[placeholder="描述目标、约束、期望结果和完成标准"]')
    await draftGoal.setValue('切换分区后仍保留的任务草稿')
    await openView('上下文与记忆')
    expect(wrapper.find('.context-panel').isVisible()).toBe(true)
    expect(wrapper.find('.memory-panel').isVisible()).toBe(true)
    await openView('会话记录')
    expect(wrapper.find('.conversation-panel').isVisible()).toBe(true)
    await openView('新建任务')
    expect((draftGoal.element as HTMLTextAreaElement).value).toBe('切换分区后仍保留的任务草稿')
    await wrapper.findAll('button').find(button => button.text() === '刷新')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.command-panel').isVisible()).toBe(true)
    expect(api.createCommandCenterMission).not.toHaveBeenCalled()
    await draftGoal.setValue('')
    await wrapper.find('.mission-item').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-workspace-panel="workshop"]').isVisible()).toBe(true)
    expect(wrapper.find('.feedback-panel').isVisible()).toBe(true)

    const text = wrapper.text()
    expect(text).toContain('规范执行链')
    expect(text).toContain('路由观察 · 仅建议，未接管执行')
    expect(text).toContain('实际执行：optimus / openclaw')
    expect(text).toContain('连续相同失败 2 次')
    expect(text).toContain('存在未解决副作用')
    expect(text).toContain('任务接收')
    expect(text).toContain('交付闭环')
    expect(text).toContain('Effect Journal')
    expect(text).toContain('执行证据门禁')
    expect(text).toContain('最终交付门禁')
    expect(text).toContain('批准补偿')
    expect(text).toContain('生产运行门禁')
    expect(text).toContain('POSTGRESQL')
    expect(text).toContain('0 个过期')
    expect(wrapper.findAll('.lifecycle-stage')).toHaveLength(8)

    api.sendCommandCenterFeedback.mockResolvedValue(mission)
    await wrapper.find('textarea[placeholder="补充范围、约束、凭据或处理意见"]').setValue('修订文档后重新复核')
    const replan = wrapper.findAll('button').find(button => button.text() === '反馈并重新规划')!
    await replan.trigger('click')
    await flushPromises()
    expect(api.sendCommandCenterFeedback).toHaveBeenCalledWith(mission.id, '修订文档后重新复核', true)

    const failed = JSON.parse(JSON.stringify(mission))
    failed.steps[0].executor = 'deterministic-v1'
    failed.steps[0].result.tool_control = { enforced: true, calls: 3, receipts: 2, denied: 0, incomplete: 1, unknown: 0, accepted: false }
    failed.steps[0].result.code_workspace = { workspace_status: 'candidate', execution_branch: 'codex/test-candidate', commit_sha: 'abc123', integrated: false }
    failed.steps[0].result.execution_profile = { role: 'worker', requested_model: 'provider/model', actual_model: null, usage: null, cost_usd: null }
    failed.advisor_reviews = [{ checkpoint: 'plan', status: 'completed', verdict: 'concerns', suggested_action: '补齐独立测试', findings: [{ message: '缺少独立测试', evidence_refs: ['step-1'] }] }]
    failed.steps[0].result.recovery_control = { enforced: true, requires_replan: true, reason_code: 'attempt_budget_exhausted' }
    for (const item of [...failed.compensations, ...failed.steps.flatMap((step: any) => step.compensations || [])]) {
      item.status = 'failed'
      item.compensation_type = 'manual_recovery'
    }
    api.getCommandCenterMission.mockResolvedValue(failed)
    await wrapper.findAll('button').find(button => button.text() === '刷新')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('确定性检查 · 无模型调用')
    expect(wrapper.text()).toContain('隔离代码候选 · 尚未合并')
    expect(wrapper.text()).toContain('工具调用控制 · 未通过')
    expect(wrapper.text()).toContain('3 次调用 · 2 条回执 · 0 次拒绝 · 1 项待核验')
    expect(wrapper.text()).toContain('实际模型 回执未提供')
    expect(wrapper.text()).toContain('检查点顾问 · 仅建议，不代替审批与验收')
    expect(wrapper.text()).toContain('补齐独立测试')
    expect(wrapper.text()).toContain('受控修复 · 已停止原步骤重试')
    const retry = wrapper.findAll('button').find(button => button.text() === '重新审批补偿')!
    expect(retry).toBeTruthy()
    expect(api.approveCommandCenterCompensation).not.toHaveBeenCalled()
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockRejectedValueOnce('cancel')
    await retry.trigger('click')
    await flushPromises()
    expect(confirm.mock.calls[0][0]).toContain('上次失败不代表没有生效')
    expect(api.approveCommandCenterCompensation).not.toHaveBeenCalled()
    confirm.mockResolvedValueOnce('confirm')
    await retry.trigger('click')
    await flushPromises()
    expect(api.approveCommandCenterCompensation).toHaveBeenCalledWith(mission.id, expect.objectContaining({ contract_hash: 'abcdef1234567890', status: 'failed' }), '已确认当前补偿合同快照')
    for (const item of [...failed.compensations, ...failed.steps.flatMap((step: any) => step.compensations || [])]) {
      item.status = 'pending_approval'
      item.last_error = 'Interrupted compensation requires reapproval'
    }
    api.getCommandCenterMission.mockResolvedValue(JSON.parse(JSON.stringify(failed)))
    await wrapper.findAll('button').find(button => button.text() === '刷新')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('实际操作可能已生效')
    api.approveCommandCenterCompensation.mockClear()
    confirm.mockRejectedValueOnce('cancel')
    await wrapper.findAll('button').find(button => button.text() === '批准补偿')!.trigger('click')
    await flushPromises()
    expect(confirm.mock.calls.at(-1)![0]).toContain('上次失败不代表没有生效')
    expect(api.approveCommandCenterCompensation).not.toHaveBeenCalled()
    confirm.mockRestore()
    // Download failures remain attached to the artifact; preparing a draft never submits it.
    api.downloadCommandCenterArtifact.mockRejectedValueOnce({ response: { status: 409, data: new Blob([JSON.stringify({ detail: '文件已变化，与该任务登记的版本不一致' })]) } })
    await wrapper.findAll('button').find(button => button.text() === '下载文件')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.artifact-download-error').text()).toContain('文件已变化')
    const draft = wrapper.findAll('button').find(button => button.text() === '准备重新交付任务')!
    Element.prototype.scrollIntoView = vi.fn()
    await draft.trigger('click')
    await flushPromises()
    expect(wrapper.find('.command-panel').isVisible()).toBe(true)
    expect(api.createCommandCenterMission).not.toHaveBeenCalled()
    const goal = wrapper.find('textarea[placeholder="描述目标、约束、期望结果和完成标准"]')
    expect((goal.element as HTMLTextAreaElement).value).toContain(mission.id)
    expect((goal.element as HTMLTextAreaElement).value).toContain('artifact-1')
    expect((goal.element as HTMLTextAreaElement).value).toContain('独立路径')
    expect(draft.attributes('disabled')).toBeDefined()
    await goal.setValue('用户编辑的草稿')
    await wrapper.findAll('button').find(button => button.text() === '刷新')!.trigger('click')
    await flushPromises()
    expect((goal.element as HTMLTextAreaElement).value).toBe('用户编辑的草稿')
    expect(wrapper.find('.artifact-download-error').exists()).toBe(true)
    URL.createObjectURL = vi.fn(() => 'blob:test')
    URL.revokeObjectURL = vi.fn()
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    api.downloadCommandCenterArtifact.mockResolvedValueOnce(new Blob(['valid']))
    await wrapper.findAll('button').find(button => button.text() === '下载文件')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.artifact-download-error').exists()).toBe(false)
    expect((goal.element as HTMLTextAreaElement).value).toBe('用户编辑的草稿')
    expect(api.createCommandCenterMission).not.toHaveBeenCalled()
    expect(anchorClick).toHaveBeenCalledOnce()
    anchorClick.mockRestore()

    // A successful submission followed by a refresh failure must keep its recovery notice visible.
    wrapper.findAllComponents({ name: 'ElSelect' }).find(select => select.props('placeholder') === '选择任务所属项目')!.vm.$emit('update:modelValue', 'project-1')
    await flushPromises()
    api.createCommandCenterMission.mockResolvedValueOnce({ mission: { ...mission, id: 'mission-created' } })
    api.getCommandCenterSummary.mockRejectedValueOnce(new Error('刷新失败'))
    await wrapper.findAll('button').find(button => button.text() === '交给擎天柱')!.trigger('click')
    await flushPromises()
    expect(api.createCommandCenterMission).toHaveBeenCalledOnce()
    expect(wrapper.find('[data-workspace-panel="create"]').isVisible()).toBe(true)
    expect(wrapper.find('.command-panel [role="alert"]').text()).toContain('提交或状态刷新未完成')
    wrapper.unmount()
  })
})
