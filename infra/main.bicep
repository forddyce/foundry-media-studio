targetScope = 'subscription'

@minLength(1)
@maxLength(64)
@description('Name of the environment, used to generate a short unique hash for all resources.')
param environmentName string

@minLength(1)
@description('Primary location for all resources. East US 2 hosts gpt-image-2/2.5, MAI-Voice, all fal video models (incl. Kling v3 Pro, US Data Zone) and Flex Consumption.')
@allowed([
  'eastus2'
  'eastus'
  'westus3'
])
@metadata({
  azd: {
    type: 'location'
  }
})
param location string

@description('References application or service contact information from a Service or Asset Management database (required by some tenants for app registrations).')
param serviceManagementReference string = ''

@description('Comma-separated client application IDs pre-authorized to call the MCP API. Defaults: VS Code, Azure CLI and the two native Microsoft Entra clients of the GitHub Copilot app / Copilot CLI (Windows/macOS broker sign-in).')
param preAuthorizedClientIds string = 'aebc6443-996d-45c2-90f0-388ff96faa56,04b07795-8ddb-461a-bbee-02f9e1bf7b46,5ecc71bb-0fa6-4d6b-a31b-de12184c4b1a,ea31b3ac-3225-4c75-b81e-34e3091871d5'

@description('Also register the MCP server URL as an Application ID URI and advertise the scope on it, so clients that validate scope-to-server binding (GitHub Copilot app / CLI) accept it. Set false if your tenant blocks HTTPS identifier URIs on unverified domains.')
param bindScopeToServerUrl bool = true

@description('OAuth2 delegated permissions for the App Service Authentication login flow.')
param delegatedPermissions array = ['User.Read']

@description('Maximum Flex Consumption instances (cost guardrail).')
param maximumInstanceCount int = 10

@description('Flex Consumption instance memory (MB). 4096 adds CPU for faster FFmpeg compositing; 2048 is the lower-memory option.')
@allowed([2048, 4096])
param instanceMemoryMB int = 4096

@description('Personal dev/fork mode: skip VNet and Private Endpoints to reduce idle cost from ~$19.84/mo to ~$0-2/mo (still uses Entra ID + managed identity, keyless).')
param devMode bool = false

@description('Days before generated media is deleted automatically.')
param mediaRetentionDays int = 30

@description('Daily cap on generated video seconds across all callers (cost guardrail).')
param maxVideoSecondsPerDay int = 300

@description('Default Azure Speech voice for narration.')
param defaultVoice string = 'en-US-Harper:MAI-Voice-2.1'

@description('Deploy the fal video models (requires the Microsoft.CognitiveServices/Fal.EnableDeploy preview feature).')
param deployFalModels bool = true

@description('Capacity for gpt-image-2 (final frames).')
param imageFinalCapacity int = 2

@description('Capacity for gpt-image-2.5-flare (previz drafts).')
param imageDraftCapacity int = 4

@description('Capacity for each fal video model deployment.')
param falCapacity int = 2

param resourceGroupName string = ''

@secure()
@minLength(32)
@description('HMAC secret for signed media download links. Generated once by the preprovision hook into the azd environment.')
param mediaLinkSecret string

@description('Id of the user identity used for testing and debugging. Leave empty if not needed.')
param principalId string = deployer().objectId

var abbrs = loadJsonContent('./abbreviations.json')
var resourceToken = toLower(uniqueString(subscription().id, environmentName, location))
var tags = { 'azd-env-name': environmentName }
var functionAppName = '${abbrs.webSitesFunctions}media-${resourceToken}'
var mcpResourceUri = bindScopeToServerUrl ? 'https://${functionAppName}.azurewebsites.net/runtime/webhooks/mcp' : ''
var deploymentStorageContainerName = 'app-package-${take(functionAppName, 32)}-${take(toLower(uniqueString(functionAppName, resourceToken)), 7)}'
var foundryAccountName = 'aif-media-${resourceToken}'
var foundryProjectName = 'media-studio'
var mediaContainerName = 'media'
var preAuthorizedClientIdsArray = !empty(preAuthorizedClientIds) ? map(split(preAuthorizedClientIds, ','), clientId => trim(clientId)) : []

var deploymentNames = {
  imageFinal: 'gpt-image-2'
  imageDraft: 'gpt-image-2.5-flare'
  ltxFast: 'ltx-2-5-fast'
  ltxPro: 'ltx-2-5-pro'
  kling: 'kling-v3-pro'
  minimax: 'minimax-h3-max'
}

var imageDeployments = [
  {
    name: deploymentNames.imageFinal
    model: { format: 'OpenAI', name: 'gpt-image-2', version: '2026-04-21' }
    sku: { name: 'GlobalStandard', capacity: imageFinalCapacity }
  }
  {
    name: deploymentNames.imageDraft
    model: { format: 'OpenAI', name: 'gpt-image-2.5-flare', version: '2026-09-08' }
    sku: { name: 'GlobalStandard', capacity: imageDraftCapacity }
  }
]

var falDeployments = [
  {
    name: deploymentNames.ltxFast
    model: { format: 'fal.ai', name: 'Fal-LTX-2.5-Fast', version: '2026-11-02' }
    sku: { name: 'GlobalStandard', capacity: falCapacity }
  }
  {
    name: deploymentNames.ltxPro
    model: { format: 'fal.ai', name: 'Fal-LTX-2.5-Pro', version: '2026-11-02' }
    sku: { name: 'GlobalStandard', capacity: falCapacity }
  }
  {
    name: deploymentNames.kling
    model: { format: 'fal.ai', name: 'Fal-Kling-V3-Pro', version: '2026-11-02' }
    sku: { name: 'DataZoneStandard', capacity: falCapacity }
  }
  {
    name: deploymentNames.minimax
    model: { format: 'fal.ai', name: 'Fal-MiniMax-H3-Max', version: '2026-11-02' }
    sku: { name: 'GlobalStandard', capacity: falCapacity }
  }
]

resource rg 'Microsoft.Resources/resourceGroups@2021-04-01' = {
  name: !empty(resourceGroupName) ? resourceGroupName : '${abbrs.resourcesResourceGroups}${environmentName}'
  location: location
  tags: tags
}

module apiUserAssignedIdentity 'br/public:avm/res/managed-identity/user-assigned-identity:0.4.1' = {
  name: 'apiUserAssignedIdentity'
  scope: rg
  params: {
    location: location
    tags: tags
    name: '${abbrs.managedIdentityUserAssignedIdentities}media-${resourceToken}'
  }
}

module appServicePlan 'br/public:avm/res/web/serverfarm:0.1.1' = {
  name: 'appserviceplan'
  scope: rg
  params: {
    name: '${abbrs.webServerFarms}${resourceToken}'
    sku: {
      name: 'FC1'
      tier: 'FlexConsumption'
    }
    reserved: true
    location: location
    tags: tags
  }
}

module storage 'br/public:avm/res/storage/storage-account:0.8.3' = {
  name: 'storage'
  scope: rg
  params: {
    name: '${abbrs.storageStorageAccounts}${resourceToken}'
    // Media is short-lived (30-day retention) and can be regenerated, so geo-redundancy isn't needed.
    skuName: 'Standard_LRS'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    dnsEndpointType: 'Standard'
    // Private only in production; devMode enables managed-identity access without ~$16/mo Private Link endpoints.
    publicNetworkAccess: devMode ? 'Enabled' : 'Disabled'
    networkAcls: {
      defaultAction: devMode ? 'Allow' : 'Deny'
      bypass: devMode ? 'AzureServices' : 'None'
    }
    blobServices: {
      containers: [
        { name: deploymentStorageContainerName }
      ]
    }
    minimumTlsVersion: 'TLS1_2'
    location: location
    tags: tags
  }
}

module vnet 'app/vnet.bicep' = if (!devMode) {
  name: 'vnet'
  scope: rg
  params: {
    vNetName: '${abbrs.networkVirtualNetworks}${resourceToken}'
    location: location
    tags: tags
  }
}

module storagePrivateEndpoints 'app/storage-private-endpoint.bicep' = if (!devMode) {
  name: 'storagePrivateEndpoints'
  scope: rg
  params: {
    location: location
    tags: tags
    virtualNetworkName: vnet.outputs.vnetName
    subnetName: vnet.outputs.peSubnetName
    resourceName: storage.outputs.name
    enableBlob: true
    enableQueue: true
    enableTable: false
  }
}

module mediaStorage 'app/storage-media.bicep' = {
  name: 'mediaStorage'
  scope: rg
  params: {
    storageAccountName: storage.outputs.name
    containerName: mediaContainerName
    retentionDays: mediaRetentionDays
  }
}

module logAnalytics 'br/public:avm/res/operational-insights/workspace:0.11.1' = {
  name: '${uniqueString(deployment().name, location)}-loganalytics'
  scope: rg
  params: {
    name: '${abbrs.operationalInsightsWorkspaces}${resourceToken}'
    location: location
    tags: tags
    dataRetention: 30
  }
}

module monitoring 'br/public:avm/res/insights/component:0.6.0' = {
  name: '${uniqueString(deployment().name, location)}-appinsights'
  scope: rg
  params: {
    name: '${abbrs.insightsComponents}${resourceToken}'
    location: location
    tags: tags
    workspaceResourceId: logAnalytics.outputs.resourceId
    disableLocalAuth: true
  }
}

module foundry 'app/foundry.bicep' = {
  name: 'foundry'
  scope: rg
  params: {
    name: foundryAccountName
    location: location
    tags: tags
    projectName: foundryProjectName
    deployments: deployFalModels ? concat(imageDeployments, falDeployments) : imageDeployments
  }
}

module foundryRbac 'app/foundry-rbac.bicep' = {
  name: 'foundryRbac'
  scope: rg
  params: {
    foundryAccountName: foundry.outputs.name
    managedIdentityPrincipalId: apiUserAssignedIdentity.outputs.principalId
    userIdentityPrincipalId: principalId
  }
}

module entraApp 'app/entra.bicep' = {
  name: 'entraApp'
  scope: rg
  params: {
    appUniqueName: '${functionAppName}-app'
    appDisplayName: 'Foundry Media Studio MCP (${functionAppName})'
    serviceManagementReference: serviceManagementReference
    functionAppHostname: '${functionAppName}.azurewebsites.net'
    mcpResourceUri: mcpResourceUri
    preAuthorizedClientIds: preAuthorizedClientIdsArray
    managedIdentityClientId: apiUserAssignedIdentity.outputs.clientId
    managedIdentityPrincipalId: apiUserAssignedIdentity.outputs.principalId
    tags: tags
  }
}

module api './app/api.bicep' = {
  name: 'api'
  scope: rg
  params: {
    name: functionAppName
    location: location
    tags: tags
    applicationInsightsName: monitoring.outputs.name
    appServicePlanId: appServicePlan.outputs.resourceId
    runtimeName: 'python'
    runtimeVersion: '3.13'
    storageAccountName: storage.outputs.name
    enableBlob: true
    enableQueue: true
    enableTable: false
    deploymentStorageContainerName: deploymentStorageContainerName
    identityId: apiUserAssignedIdentity.outputs.resourceId
    identityClientId: apiUserAssignedIdentity.outputs.clientId
    maximumInstanceCount: maximumInstanceCount
    instanceMemoryMB: instanceMemoryMB
    virtualNetworkSubnetId: devMode ? '' : vnet.outputs.appSubnetID
    authExcludedPaths: ['/api/media/*', '/api/media']
    appSettings: {
      AZURE_CLIENT_ID: apiUserAssignedIdentity.outputs.clientId
      MEDIA_LINK_SECRET: mediaLinkSecret
      FOUNDRY_ACCOUNT_NAME: foundry.outputs.name
      FOUNDRY_RESOURCE_ID: foundry.outputs.resourceId
      FOUNDRY_REGION: location
      FOUNDRY_PROJECT_NAME: foundryProjectName
      IMAGE_DEPLOYMENT_FINAL: deploymentNames.imageFinal
      IMAGE_DEPLOYMENT_DRAFT: deploymentNames.imageDraft
      VIDEO_DEPLOYMENT_LTX_FAST: deploymentNames.ltxFast
      VIDEO_DEPLOYMENT_LTX_PRO: deploymentNames.ltxPro
      VIDEO_DEPLOYMENT_KLING: deploymentNames.kling
      VIDEO_DEPLOYMENT_MINIMAX: deploymentNames.minimax
      MEDIA_BLOB_ENDPOINT: storage.outputs.primaryBlobEndpoint
      MEDIA_CONTAINER: mediaContainerName
      DEFAULT_VOICE: defaultVoice
      MAX_VIDEO_SECONDS_PER_DAY: string(maxVideoSecondsPerDay)
    }
    authClientId: entraApp.outputs.applicationId
    authIdentifierUri: entraApp.outputs.identifierUri
    mcpResourceUri: mcpResourceUri
    authExposedScopes: entraApp.outputs.exposedScopes
    authTenantId: tenant().tenantId
    delegatedPermissions: delegatedPermissions
    preAuthorizedClientIds: preAuthorizedClientIdsArray
  }
  dependsOn: [
    storagePrivateEndpoints
  ]
}

module rbac 'app/rbac.bicep' = {
  name: 'rbacAssignments'
  scope: rg
  params: {
    storageAccountName: storage.outputs.name
    appInsightsName: monitoring.outputs.name
    managedIdentityPrincipalId: apiUserAssignedIdentity.outputs.principalId
    userIdentityPrincipalId: principalId
    enableBlob: true
    enableQueue: true
    enableTable: false
    allowUserIdentityPrincipal: true
  }
}

output AZURE_LOCATION string = location
output AZURE_TENANT_ID string = tenant().tenantId
output AZURE_RESOURCE_GROUP string = rg.name
output SERVICE_API_NAME string = api.outputs.SERVICE_API_NAME
output SERVICE_API_DEFAULT_HOSTNAME string = api.outputs.SERVICE_MCP_DEFAULT_HOSTNAME
output AZURE_FUNCTION_NAME string = api.outputs.SERVICE_API_NAME
output MCP_SERVER_URL string = 'https://${api.outputs.SERVICE_MCP_DEFAULT_HOSTNAME}/runtime/webhooks/mcp'

output FOUNDRY_ACCOUNT_NAME string = foundry.outputs.name
output FOUNDRY_RESOURCE_ID string = foundry.outputs.resourceId
output FOUNDRY_PROJECT_NAME string = foundryProjectName
output FOUNDRY_REGION string = location
output IMAGE_DEPLOYMENT_FINAL string = deploymentNames.imageFinal
output IMAGE_DEPLOYMENT_DRAFT string = deploymentNames.imageDraft
output VIDEO_DEPLOYMENT_LTX_FAST string = deploymentNames.ltxFast
output VIDEO_DEPLOYMENT_LTX_PRO string = deploymentNames.ltxPro
output VIDEO_DEPLOYMENT_KLING string = deploymentNames.kling
output VIDEO_DEPLOYMENT_MINIMAX string = deploymentNames.minimax
output MEDIA_BLOB_ENDPOINT string = storage.outputs.primaryBlobEndpoint
output MEDIA_CONTAINER string = mediaContainerName
output DEFAULT_VOICE string = defaultVoice
output MAX_VIDEO_SECONDS_PER_DAY string = string(maxVideoSecondsPerDay)

output ENTRA_APPLICATION_ID string = entraApp.outputs.applicationId
output ENTRA_IDENTIFIER_URI string = entraApp.outputs.identifierUri
output ENTRA_SERVICE_PRINCIPAL_ID string = entraApp.outputs.servicePrincipalId
output MCP_SCOPE string = '${!empty(mcpResourceUri) ? mcpResourceUri : entraApp.outputs.identifierUri}/user_impersonation'
output AUTH_ENABLED bool = api.outputs.AUTH_ENABLED
output PRE_AUTHORIZED_CLIENT_IDS string = preAuthorizedClientIds
