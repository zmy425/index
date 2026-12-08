import type { PageResult } from '@/types/common'
import type { Material, MaterialDetail, MaterialQuery, MaterialVersion, Classification } from '@/types/material'
import type { components } from '@/types/api.generated'
import { toContractId, toInternalId } from '@/types/common'
import { adaptMaterial, adaptMaterialDetail, adaptPage } from './adapters'
import { paths } from './endpoints'
import { request } from './http'

type Api = components['schemas']

/**
 * 材料接口。
 *
 * 已迁到契约 v1.0.0 的：detail / upload / uploadVersion / parse(→reparse) / parseStatus
 * 仍走旧路径的：
 *   - list()  契约没有跨项目材料列表（只有 /projects/{id}/materials），
 *             页面目前是"全部项目"视图，所以先保留旧路径，等乙加聚合接口或我们改交互
 */
export const materialApi = {
  /** 跨项目材料列表（契约 GET /materials） */
  async list(query: MaterialQuery): Promise<PageResult<Material>> {
    const page = await request.get<{
      items: Api['Material'][]
      total: number
      page: number
      page_size: number
    }>('/materials', {
      params: {
        page: query.page,
        page_size: query.size,
        project_id: query.projectId ? toContractId(query.projectId) : undefined,
        type: query.type || undefined,
        classification: query.classification || undefined,
        parse_status: query.parseStatus || undefined,
        keyword: query.keyword || undefined,
      },
    })
    return adaptPage(page, adaptMaterial)
  },

  /** 项目内材料列表（契约路径，已就绪，等 list() 的交互方案确定后切换） */
  async listByProject(projectId: string, query: MaterialQuery): Promise<PageResult<Material>> {
    const page = await request.get<{
      items: Api['Material'][]
      total: number
      page: number
      page_size: number
    }>(paths.projectMaterials(projectId), {
      params: {
        page: query.page,
        page_size: query.size,
        type: query.type || undefined,
        classification: query.classification || undefined,
        parse_status: query.parseStatus || undefined,
      },
    })
    return adaptPage(page, adaptMaterial)
  },

  /**
   * 版本历史。
   *
   * ⚠️ 后端 `GET /materials/{id}` **不返回** `versions`（契约 Material 也没有该字段），
   * 必须单独调 `GET /materials/{id}/versions`。之前只读详情里的嵌套字段，
   * 导致版本表恒为空——这是乙 12/07 清单里指出的 P0 缺陷。
   */
  async versions(id: string): Promise<MaterialVersion[]> {
    const list = await request.get<Api['MaterialVersion'][]>(paths.materialVersions(id))
    const materialId = toInternalId(id)
    return (list ?? []).map((version) => ({
      // 契约的 MaterialVersion 没有 id，用「材料id-v版本号」合成稳定 id
      id: `${materialId}-v${version.version_no}`,
      versionNo: version.version_no,
      fileName: version.filename ?? '',
      sizeBytes: version.size ?? 0,
      uploaderName: version.uploader?.name ?? '',
      isCurrent: version.is_current,
      createdAt: version.created_at,
    }))
  },

  async detail(id: string): Promise<MaterialDetail> {
    // 详情 + 版本并发拉，版本接口失败不影响主信息
    const [detail, versions] = await Promise.all([
      request.get<Api['Material'] & { versions?: Api['MaterialVersion'][] }>(paths.material(id)),
      this.versions(id).catch(() => [] as MaterialVersion[]),
    ])
    const base = adaptMaterialDetail(detail)
    base.versions = versions
    return base
  },

  /**
   * 取下载链接（后端返回签名 URL，不是文件流）。
   * 可选 version_no 指定历史版本；不传取当前版本。
   */
  async download(id: string, versionNo?: number): Promise<{ url: string; expiresAt: string }> {
    const data = await request.get<{ url: string; expires_at?: string; expiresAt?: string }>(
      paths.materialDownload(id),
      { params: versionNo ? { version_no: versionNo } : undefined },
      { silent: true },
    )
    return { url: data.url, expiresAt: data.expires_at ?? data.expiresAt ?? '' }
  },

  /**
   * 上传材料：multipart/form-data（projectId / type / title / classification / reason / file）
   * 契约里上传挂在项目下，所以从表单里取 projectId 决定路径。
   */
  async upload(form: FormData): Promise<Material> {
    const projectId = String(form.get('projectId') ?? '')
    const url = projectId ? paths.projectMaterials(projectId) : '/materials'
    const material = await request.post<Api['Material']>(url, form)
    return adaptMaterial(material)
  },

  /** 追加新版本（FR-08）：成功后当前版本号 +1，解析状态回到 parsing */
  async uploadVersion(id: string, form: FormData): Promise<Material> {
    const material = await request.post<Api['Material']>(paths.materialVersions(id), form)
    return adaptMaterial(material)
  },

  /** 解析失败重试（W3）：契约把它叫 reparse */
  async parse(id: string): Promise<Material> {
    const material = await request.post<Api['Material']>(paths.materialReparse(id))
    return adaptMaterial(material)
  },

  /** 解析状态（契约路径，供轮询使用） */
  async parseStatus(id: string): Promise<{
    parseStatus: string
    progress?: number
    errorMessage?: string | null
    canReparse: boolean
  }> {
    const status = await request.get<Api['ParseStatusResult']>(paths.materialParseStatus(id))
    return {
      parseStatus: String(status.parse_status),
      progress: status.progress,
      errorMessage: status.error_message ?? null,
      canReparse: status.can_reparse,
    }
  },

  /** 调整密级（FR-05，仅本项目教师）：上调必须带 reason（后端 40003 兜底） */
  async updateClassification(
    id: string,
    classification: Classification,
    reason?: string,
  ): Promise<Material> {
    const material = await request.patch<Api['Material']>(paths.materialClassification(id), {
      classification,
      reason: reason || undefined,
    })
    return adaptMaterial(material)
  },
}
