import {
  Activity, BarChart3, Bot, Bug, CloudSun, Compass, FileText, FlaskConical,
  Leaf, PanelsTopLeft, Satellite, Sprout, Wheat,
} from 'lucide-react'

export const pages = [
  { id: 'overview', label: 'Overview', hi: 'अवलोकन', icon: PanelsTopLeft, group: 'Workspace' },
  { id: 'farms', label: 'Farm management', hi: 'खेत प्रबंधन', icon: Sprout, group: 'Workspace' },
  { id: 'crops', label: 'Crop intelligence', hi: 'फसल सलाह', icon: Wheat, group: 'Field intelligence' },
  { id: 'soil', label: 'Soil laboratory', hi: 'मृदा प्रयोगशाला', icon: FlaskConical, group: 'Field intelligence' },
  { id: 'climate', label: 'Climate monitor', hi: 'जलवायु निगरानी', icon: CloudSun, group: 'Field intelligence' },
  { id: 'disease', label: 'Disease scanner', hi: 'रोग जांच', icon: Bug, group: 'Field intelligence' },
  { id: 'market', label: 'Market intelligence', hi: 'बाजार जानकारी', icon: BarChart3, group: 'Field intelligence' },
  { id: 'geospatial', label: 'Satellite monitor', hi: 'उपग्रह निगरानी', icon: Satellite, group: 'Field intelligence' },
  { id: 'twin', label: 'Farm digital twin', hi: 'डिजिटल खेत', icon: Compass, group: 'Planning' },
  { id: 'optimization', label: 'Crop optimization', hi: 'फसल अनुकूलन', icon: BarChart3, group: 'Planning' },
  { id: 'sustainability', label: 'EcoScore', hi: 'इकोस्कोर', icon: Leaf, group: 'Planning' },
  { id: 'copilot', label: 'AI copilot', hi: 'कृषि सहायक', icon: Bot, group: 'Planning' },
  { id: 'reports', label: 'Reports', hi: 'रिपोर्ट', icon: FileText, group: 'Planning' },
  { id: 'health', label: 'System health', hi: 'सिस्टम स्थिति', icon: Activity, group: 'System' },
] as const
